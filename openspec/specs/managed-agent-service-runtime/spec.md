# managed-agent-service-runtime Specification

## Purpose

Define how Houmao owns, supervises, and recovers an agent whose native protocol endpoint persists across multiple managed requests.

## Requirements

### Requirement: One owner maintains the native connection

A service-mode launch SHALL establish an owner in the selected execution context that supervises the provider, owns its protocol connection, and serves the same agent across turns. Readiness SHALL require native initialization and a verified logical session. A client or gateway lifecycle change SHALL preserve the existing owner and provider.

#### Scenario: A client disconnects between turns

- **WHEN** two independent manager or gateway invocations submit successive prompts
- **THEN** both use the verified service incarnation and logical session and no provider is started for the second prompt

#### Scenario: Gateway restarts during active work

- **WHEN** the authenticated gateway reattaches to the current owner
- **THEN** the active operation remains observable and any terminal evidence stays attributable to its original request

### Requirement: Dispatch and recovery bind service and operation identities

The owner SHALL bind each accepted operation to the managed generation, service incarnation, native session, and request or turn correlation available on the wire. It SHALL persist active or uncertain work across caller loss and fence stale input, cancellation, replies, and events. Uncertain handoff SHALL NOT trigger automatic replay.

#### Scenario: Two public callers target one service

- **WHEN** manager and gateway calls compete before a service accepts either request
- **THEN** they share the same verified owner reservation
- **AND** only the request that owns the current service slot can cross the native prompt boundary

#### Scenario: An old service sends a late notification

- **WHEN** a new incarnation exists after the previous connection was lost
- **THEN** the late event cannot release the new slot or settle a different request

#### Scenario: Owner dies during a native write

- **WHEN** a replacement controller finds a request with uncertain native admission
- **THEN** it preserves the uncertainty, refuses conflicting mutation, and reconciles only from bound evidence

### Requirement: Service lifecycle and access are owner-bound

Verified owner-side stop SHALL reap the service and owned descendants. Explicit relaunch SHALL establish a new incarnation and require exact native continuation when selected. Missing or incompatible saved authorities SHALL fail before native prompt dispatch. Raw protocol endpoints and authentication material SHALL remain owner-private.

#### Scenario: Relaunch requests continuation

- **WHEN** the operator asks to continue a saved native session on a new service incarnation
- **THEN** the adapter verifies the saved ID, home and workspace before marking the new connection ready or fails explicitly

#### Scenario: Another local owner has an endpoint

- **WHEN** a client presents a service handle from another agent or obsolete generation
- **THEN** the owner refuses control without exposing the native protocol or its credentials

### Requirement: Bidirectional service traffic continues during a turn

The owner SHALL continuously drain protocol output, separate diagnostics, and route correlated notifications, live progress, settlements, and provider interactions while requests are pending. On a healthy active turn, the owner SHALL emit throttled progress and periodic heartbeats so callers decouple transport liveness from turn duration. Unsupported interactions SHALL fail cleanly and native policy SHALL remain enforceable.

#### Scenario: Native approval blocks prompt settlement

- **WHEN** the provider issues an approval request before returning a prompt response
- **THEN** the negotiated policy handles or declines it while the protocol reader continues draining messages

#### Scenario: A cancellation response precedes terminal evidence

- **WHEN** the provider accepts an interrupt while the native turn is still running
- **THEN** the owner retains that operation as pending until native settlement or explicitly bounded uncertainty

#### Scenario: Long silent tool execution stays alive on the owner channel

- **WHEN** an admitted service turn runs a silent tool call for longer than five minutes while the native process and protocol pipe remain healthy
- **THEN** the owner continues emitting periodic liveness heartbeats to connected callers
- **AND THEN** the caller transport does not drop the live turn due to a fixed read timeout

#### Scenario: Owner daemon becomes unresponsive during an active turn

- **WHEN** the service owner process stalls or exits without sending progress or heartbeats within the transport liveness window
- **THEN** the connected caller detects the lost owner channel and inspects durable state rather than hanging indefinitely

### Requirement: Service turn execution budgets are configurable and default to unbounded

The service runtime SHALL keep control-plane bounds finite while making turn wall-clock (`turn_timeout_seconds`) and inactivity (`inactivity_timeout_seconds`) budgets configurable at launch and per prompt, defaulting to unbounded. Non-positive, boolean, or non-finite values SHALL fail validation before dispatch. Active tool executions and pending permission waits SHALL pause inactivity accounting so silent commands are not treated as idle models.

#### Scenario: Default unbounded turn exceeds five minutes while healthy

- **WHEN** a prompt is submitted to a healthy service without an explicit `turn_timeout_seconds` or `inactivity_timeout_seconds`
- **AND WHEN** the native agent continues thinking, calling tools, or compiling for more than 300 seconds before settling normally
- **THEN** the owner does not time out the turn or mark it `uncertain`
- **AND THEN** the turn settles as `completed` with its attributable output and admission remains open for the next turn

#### Scenario: Inactivity timeout does not fire during active tool execution

- **WHEN** a prompt specifies a finite `inactivity_timeout_seconds`
- **AND WHEN** the provider reports an in-progress tool call that produces no further protocol notifications for longer than `inactivity_timeout_seconds` before completing
- **THEN** the inactivity watchdog does not expire while the tool call remains active

#### Scenario: Invalid turn timeout configuration is rejected before dispatch

- **WHEN** a launch config or prompt supplies `turn_timeout_seconds` or `inactivity_timeout_seconds` as `0`, negative, `NaN`, infinite, or boolean
- **THEN** validation rejects the request before reserving or writing to the native service

### Requirement: Expired service turn timeouts cancel natively before uncertainty

When a caller-configured `turn_timeout_seconds` or `inactivity_timeout_seconds` expires on a healthy service connection, the owner SHALL send attributable native cancellation first and settle as `interrupted` with a structured timeout diagnostic if cancellation settles within its bounded window. It SHALL degrade to `uncertain` only if cancellation fails to settle or the native connection breaks.

#### Scenario: Configured wall-clock turn timeout cancels cleanly before uncertainty

- **WHEN** a caller submits a prompt with a finite `turn_timeout_seconds` and the turn is still running when that deadline expires on a healthy connection
- **THEN** the owner issues attributable native cancellation for that active operation and waits up to the bounded cancellation window
- **AND THEN** if the peer settles the cancellation, the turn ends as `interrupted` with a `turn_timeout` diagnostic and admission reopens without requiring relaunch

#### Scenario: Configured timeout degrades to uncertain if peer ignores cancel

- **WHEN** a caller-configured timeout triggers native cancellation and the peer fails to settle within the bounded cancellation window or drops the connection
- **THEN** the owner marks the operation `uncertain` and keeps conflicting admission closed until reconciled or explicitly relaunched

#### Scenario: Inactivity timeout cancels a genuinely idle model turn

- **WHEN** a prompt specifies a finite `inactivity_timeout_seconds`
- **AND WHEN** zero correlated native activity frames arrive while no tool call or permission wait is active for longer than `inactivity_timeout_seconds`
- **THEN** the owner initiates attributable native cancellation and settles as `interrupted` with an `inactivity_timeout` diagnostic when cancellation succeeds

### Requirement: Service owners publish bounded live turn activity

During an active service turn, the owner SHALL publish a bounded, request-correlated activity summary (`phase`, `last_activity_at_utc`, monotonic `activity_sequence`, `active_tool_count`, `thought_chunks_seen`, and `message_chunks_seen`). High-frequency token deltas SHALL be coalesced and flushed at a bounded cadence. Pre-admission replay and foreign traffic SHALL NOT mutate turn activity, and snapshots SHALL omit credentials, raw prompts, and private tool payloads.

#### Scenario: Streaming thinking tokens advance live activity

- **WHEN** a provider emits correlated thinking deltas while an admitted turn is running
- **THEN** the owner updates `phase` to `thinking`, increments `thought_chunks_seen` and `activity_sequence`, refreshes `last_activity_at_utc`, and publishes throttled progress updates to observations and connected callers

#### Scenario: Tool call transitions phase and active tool count

- **WHEN** a provider reports a correlated tool call starting and later completing
- **THEN** the owner updates `phase` to `tool_running` with `active_tool_count` incremented while the tool runs, and decrements `active_tool_count` when the tool completes

#### Scenario: History replay before admission does not fabricate turn activity

- **WHEN** a service replays historical messages during session load or resume before a new prompt is admitted
- **THEN** those historical notifications do not populate or advance active turn activity or chunk counters for the subsequent prompt
