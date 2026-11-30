# houmao-mgr-error-diagnostics Specification

## Purpose
Define actionable operator-facing diagnostics for maintained `houmao-mgr` command failures.

## Requirements
### Requirement: Maintained CLI failures are user-actionable
Maintained `houmao-mgr` commands SHALL render expected user, environment, project, registry, and runtime-state failures as user-actionable diagnostics.

The primary error message SHALL identify the failed operation and the root cause in operator-facing terms.

When available, the diagnostic SHALL include the affected target and concise evidence such as agent name, agent id, lifecycle state, tmux session, manifest path, session root, selected project root, mailbox root, or pair authority URL.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

When a clear recovery exists, the diagnostic SHALL include a next action using maintained `houmao-mgr` command surfaces.

The primary error message MUST NOT be only a Python implementation exception class name such as `AssertionError`, `KeyError`, `RuntimeError`, or `ValueError`.

#### Scenario: Stale gateway status explains the stale authority
- **WHEN** an operator runs `houmao-mgr agents single --agent-name alice gateway status`
- **AND WHEN** the local registry record for `alice` is active but its local tmux authority is stale or missing
- **THEN** the command fails with a diagnostic that names gateway status as the failed operation
- **AND THEN** the diagnostic identifies `alice` and the managed-agent id when available
- **AND THEN** the diagnostic explains that the registry record points at stale or missing local runtime authority
- **AND THEN** the diagnostic includes a maintained recovery command such as managed-agent stop, relaunch, list, or registry cleanup
- **AND THEN** the diagnostic does not render `Error: AssertionError` as the primary error

#### Scenario: Missing local selector keeps existing actionable guidance
- **WHEN** an operator runs a maintained scoped managed-agent command with a friendly name that has no local registry match
- **AND WHEN** fallback lookup through the default pair authority also fails
- **THEN** the command fails with a diagnostic that explains no local managed agent matched the friendly name
- **AND THEN** the diagnostic includes the pair authority failure detail
- **AND THEN** the diagnostic tells the operator to retry with `houmao-mgr agents global list`, the correct friendly name, or `--agent-id`

### Requirement: Live-controller operations reject stale and degraded local targets explicitly
Managed-agent operations that require a live local runtime controller SHALL reject `local_stale` and `local_degraded` targets with an explicit `click.ClickException` before dereferencing `target.controller`.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The diagnostic SHALL distinguish operations that can mutate lifecycle recovery, such as `stop` and `relaunch`, from read/control operations that require an already-live authority, such as gateway status, gateway TUI state, gateway reminders, gateway mail-notifier status, managed-agent state, prompt, interrupt, mail status, and workspace operations.

#### Scenario: Gateway TUI command rejects stale target before controller access
- **WHEN** a gateway TUI command resolves a managed-agent target as `local_stale`
- **THEN** the command fails with a stale-authority diagnostic before reading `target.controller`
- **AND THEN** the diagnostic names the gateway TUI operation
- **AND THEN** the diagnostic includes the stale target's managed-agent evidence and a recovery command
- **AND THEN** the command does not expose a bare assertion failure

#### Scenario: Managed-agent state command rejects degraded target before controller access
- **WHEN** a managed-agent state or detail command resolves a target as `local_degraded`
- **THEN** the command fails with a degraded-authority diagnostic before reading `target.controller`
- **AND THEN** the diagnostic tells the operator that lifecycle recovery is required before state inspection can use the local authority
- **AND THEN** the command does not expose a bare assertion failure

#### Scenario: Stop keeps lifecycle recovery behavior
- **WHEN** a stop command resolves a target as `local_stale` or `local_degraded`
- **THEN** the command uses the existing lifecycle recovery behavior for broken active local records
- **AND THEN** the command does not replace that recovery path with a read-only stale-authority rejection

### Requirement: Unexpected internal failures use an explicit fallback message
The top-level `houmao-mgr` entrypoint SHALL render uncaught unexpected exceptions as internal failures rather than as normal domain errors.

For an uncaught exception with an empty message, the fallback diagnostic SHALL include a stable phrase identifying an unexpected internal error and SHALL include the exception class as diagnostic evidence.

For an uncaught exception with a non-empty message, the fallback diagnostic SHALL include the stable internal-error phrase and the exception detail.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The fallback SHALL continue to suppress Python tracebacks in normal operator output.

#### Scenario: Empty AssertionError is not the whole message
- **WHEN** a maintained command unexpectedly raises an empty `AssertionError`
- **THEN** the top-level CLI fails with an unexpected-internal-error diagnostic
- **AND THEN** the diagnostic includes `AssertionError` as evidence
- **AND THEN** the diagnostic does not render `Error: AssertionError` as the complete message
- **AND THEN** the diagnostic does not include a Python traceback

#### Scenario: Non-empty unexpected exception remains reportable
- **WHEN** a maintained command unexpectedly raises a non-domain exception with a non-empty message
- **THEN** the top-level CLI fails with an unexpected-internal-error diagnostic
- **AND THEN** the diagnostic includes the exception detail
- **AND THEN** the diagnostic does not include a Python traceback

### Requirement: Similar implementation-level CLI messages are scanned and covered
The change SHALL include a focused scan of maintained `houmao-mgr` public command paths for implementation-level error rendering patterns.

The scan SHALL cover generic `except Exception` handlers, `str(exc) or exc.__class__.__name__` renderers, `raise click.ClickException(str(exc))` conversions on public command boundaries, and assertion-backed access to `ManagedAgentTarget.client`, `ManagedAgentTarget.controller`, or `ManagedAgentTarget.record`.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Issues found by the scan SHALL be fixed in this change when they affect maintained public command output and have enough local context to produce an actionable diagnostic.

Issues that are test-only, demo-only, non-public, or require a larger design change MAY be documented as out of scope rather than fixed in this change.

#### Scenario: Public command scan drives fixes
- **WHEN** the implementation work starts
- **THEN** the maintainer scans maintained public `houmao-mgr` command paths for implementation-level error rendering patterns
- **AND THEN** each fixed issue receives focused regression coverage or is documented as out of scope in the task evidence

#### Scenario: Regression tests reject bare implementation errors
- **WHEN** focused unit tests exercise known stale/degraded target paths and root fallback paths
- **THEN** the tests assert that the output contains actionable cause or internal-error wording
- **AND THEN** the tests assert that bare implementation exception class names are not the complete primary error message

### Requirement: Unavailable terminal inspection does not authorize recovery

When a required probe cannot inspect the selected terminal, `houmao-mgr` SHALL report inspection unavailable with the selected agent and a safe reason. Stale or degraded recovery SHALL require evidence of the corresponding condition on the recorded owner socket. An inconclusive probe SHALL preserve the agent, its runtime artifacts, and its registry record.

#### Scenario: Fixture shim refuses the peer socket

- **WHEN** a terminal-dependent operation selects a registered peer and the socket probe is rejected
- **THEN** the command reports that it could not inspect the peer's terminal
- **AND THEN** the response contains neither a stale-session claim nor stale-recovery guidance
- **AND THEN** the command makes no lifecycle change and does not retry on the ambient tmux server

#### Scenario: Pane observation fails after the session is found

- **WHEN** the owner socket confirms the session exists but the primary surface check cannot complete
- **THEN** the result reports unavailable inspection unless another qualified observation establishes the actual condition

#### Scenario: Terminal check cannot justify registry removal

- **WHEN** session cleanup or registry cleanup sees a fresh active record and the selected terminal cannot be inspected
- **THEN** it preserves the registry record and reports the unavailable check
- **AND THEN** session cleanup preserves the runtime artifacts

#### Scenario: Recorded owner confirms a missing session

- **WHEN** the owner-side probe confirms absence of the recorded session and recovery verifies the selected generation
- **THEN** an authorized lifecycle command can take the existing stale recovery path

### Requirement: Maintained Command Help Is Available Before Target Resolution

A maintained `houmao-mgr` command or group SHALL serve explicit help for its actual path offline before requiring a target selector, identity, signer, project initialization, or live service. Execution SHALL still validate every selector and permission required by the selected command.

#### Scenario: An Agent Discovers a Nested Operation

- **WHEN** the agent runs `houmao-mgr agents single access request --help` without a selected agent, registry, or reachable gateway
- **THEN** it receives exit status zero and the request command’s arguments, scoped options, and applicable parent selector guidance
- **AND** the invocation performs no target lookup, signing, connection, or mutation

#### Scenario: An Agent Executes the Operation Without a Target

- **WHEN** the agent actually invokes the single-agent operation without a required selector
- **THEN** it receives a nonzero actionable usage error identifying the selector requirement

### Requirement: Machine-Readable Usage Failures Identify the Next Command

In JSON print mode a maintained manager invocation that fails argument parsing or usage validation SHALL emit exactly one JSON error document on stderr, leave stdout empty, and exit nonzero. It SHALL identify a stable error code, the deepest recognized command path, a safely identifiable argument or option, and a valid help command. Plain and fancy modes SHALL retain human-readable errors.

#### Scenario: An Agent Mistypes a Gateway Subcommand

- **WHEN** the agent runs `houmao-mgr --print-json agents self gateway no-such-command`
- **THEN** it receives a JSON usage error pointing to `houmao-mgr agents self gateway --help` and no human usage banner

#### Scenario: An Invalid Option Contains Sensitive Input

- **WHEN** an unrecognized option includes a private value or a malformed positional argument could be sensitive
- **THEN** the diagnostic names the recognized command and safe option or argument label where possible, omits submitted values and raw argv, and suggests a help command for that path

#### Scenario: A Usage Failure Precedes the Leaf Callback

- **WHEN** a required option is missing or a parent selector is ambiguous and JSON output was selected explicitly or by the supported environment setting
- **THEN** the same parseable error contract applies before service or credential access
