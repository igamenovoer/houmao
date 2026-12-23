# Design

## Context

`ManagedServiceSession._start_owner()` acquires the shared Hermes host, launches the per-agent supervisor in tmux, and starts a 45-second wait. The manager checks `startup-failure.json` and `descriptor.json` in a directory unique to the service incarnation. A descriptor triggers a probe of the expected native session. [Service runtime](../../../src/houmao/agents/realm_controller/backends/service_runtime.py) · [Motivation](proposal.md#why)

The supervisor runs in a separate process. It activates the managed profile, opens `provider-stderr.log`, negotiates the Agent Client Protocol (ACP), binds a session, and verifies its edit mode. Its final readiness checks and descriptor publication happen after the adapter returns. Fresh-launch rollback runs in the manager process. [Hermes ACP adapter](../../../src/houmao/agents/realm_controller/backends/hermes_acp_service.py) · [Service supervisor](../../../src/houmao/agents/realm_controller/backends/service_owner.py) · [Startup rollback](../../../src/houmao/agents/realm_controller/startup_rollback.py)

## Goals / Non-Goals

The design targets the owner-side `houmao-mgr` launch error and explicit relaunch result for `hermes_service`. The readiness decision belongs to the verified descriptor and probe. Shared-host startup has its own deadline and daemon log. Other service providers and delegated transport error policies lie outside this change. [Timeout requirements](specs/hermes-agent-runtime/spec.md) · [Execution-owner error boundary](../../../src/houmao/execution/owner.py)

## Decisions

### Record the Step Before Entering It

Use one atomic, owner-private `startup-progress.json` under the current service incarnation. Its fields are `generation_id`, `service_incarnation`, and an enumerated `phase`. Use the existing service record writer and bounded private reader. The manager renders phase labels from a fixed mapping. Raw peer text and log paths have no place in this record. [Private service records](../../../src/houmao/agents/realm_controller/backends/service_runtime.py)

| Where the supervisor writes | Step reported |
| --- | --- |
| Before ensuring the named profile and its startup policy | Activating the Hermes profile |
| Before resolving a requested exact session and again before verifying the selected native session and workspace | Verifying the native session |
| Before opening the provider log and spawning the ACP client | Starting the ACP client |
| Before the `initialize` request | Negotiating ACP |
| Before `session/new` or `session/load` | Creating or resuming the ACP session, as selected |
| Before establishing the selected session edit mode | Verifying the edit mode |
| In the supervisor, before the final connection checks, socket setup, and descriptor write | Publishing service readiness |

Only the supervisor writes progress. It replaces the record at step boundaries. A diagnostic write error leaves the provider's startup outcome authoritative. The timeout labels the step as *last reported*, which is accurate even if a later progress write failed. Parsing stderr would miss profile activation, which precedes log creation. Adding phases to `startup-owner.json` would couple optional diagnostics to the process identity used for rollback.

### Resolve Readiness and Failure Before Formatting a Timeout

Use the existing 45-second monotonic deadline. At the final poll for a Hermes service, check the explicit failure record first and the readiness descriptor second. Pass a descriptor through the ordinary identity checks and probe. When neither record is present, read progress once and require the current generation, service incarnation, and a known phase. This final observation adds no retry interval. Increasing the budget would delay reporting and still leave the manager unable to name the step.

> Native service startup timed out after 45 s. Last reported Hermes step was creating the ACP session. See the private log on the execution owner at `<service-directory>/provider-stderr.log`.

If progress is unavailable, say that Houmao waited for the Hermes service supervisor to publish readiness and that the last step is unavailable. Evaluate the log independently. Explicit launch failures use the existing allowlisted startup check. Relaunch already returns the backend error through `SessionControlResult.detail`. [Failure checks](../../../src/houmao/agents/realm_controller/errors.py) · [Launch and relaunch handling](../../../src/houmao/agents/realm_controller/backends/service_runtime.py)

### Retain the Exact Log in the Process That Owns Rollback

The manager derives `provider-stderr.log` from its own private directory for this attempt. Open the fixed path without following links or blocking on a special file. Check the open file's metadata for an owner-readable, owner-private regular file belonging to the execution owner. A missing or unsafe candidate yields a phase-only diagnostic. The manager can make this decision without reading log contents.

Before raising the timeout in a fresh launch, register the verified path with the manager's active `RuntimeStartup.retain_diagnostic()`. The supervisor's Python context is separate and cannot register a path with that transaction. Rollback stops the acquired processes and removes the other fresh launch artifacts, including the private startup configuration. Explicit relaunch uses a new incarnation directory under the existing session. Its direct cleanup can leave the verified log at that path. The shared host's daemon log spans multiple workers and belongs to a different wait. [Rollback retention](../../../src/houmao/agents/realm_controller/startup_rollback.py) · [Host startup diagnostics](../../../src/houmao/agents/realm_controller/backends/hermes_native.py)

```mermaid
sequenceDiagram
    participant S as Hermes service supervisor
    participant D as Private service directory
    participant M as Owner-side manager
    participant R as Fresh-launch rollback
    S->>D: Record step before starting native operation
    M->>D: Check for failure or readiness at deadline
    D-->>M: Neither result is present
    M->>D: Read last step and check provider log metadata
    opt Verified log exists
        M->>R: Register the exact path for retention
    end
    M->>R: Raise timeout and unwind startup
    R->>D: Remove other fresh launch artifacts
```

## Risks / Trade-offs

- **A step is recorded just before a stall or crash.** It identifies the last operation entered. The message leaves the cause of the stall open.
- **Retries and siblings have their own evidence.** Select the manager's incarnation directory and validate both identity fields in the progress record. A retry with missing progress receives a fallback for that retry.
- **A private log outlives its failed launch.** Retain only the verified file and its enclosing directories. Verify with integration coverage that the path opens after cleanup and that log contents stay out of the operator error.

## Migration Plan

Ship the supervisor writer and manager reader together. Existing service sessions use their ordinary readiness records. An absent progress record already selects the fallback. Reverting the change restores the earlier timeout handling on subsequent launches.
