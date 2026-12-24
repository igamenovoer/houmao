# Design

## Context

This design is for contributors maintaining Houmao’s manager, runtime, and Web supervisor. The [proposal](proposal.md) links the original DSH report. At `v3.3.1` (`4af98509`), the same six cases ran on Kimi Code 2.10.1 with DeepSeek Flash, tmux 3.4, and a background gateway. Every measured launch started connected and healthy. No prompts were submitted.

| Case | Observed behavior | Evidence that isolates the cause |
| --- | --- | --- |
| A. Stop and remove | Service retired. Web remained stopped and marked relaunchable after losing its session directory. | The Web trace showed a successful unlink of `manifest.json` followed by an open of that path returning `ENOENT`. Web purge also failed after deletion. |
| B. Session lost, server alive | Both restarts exited 0 with `success: false`. A detached gateway survived each attempt. | Retrying `start` traced the failure to gateway detach publishing `HOUMAO_MANIFEST_PATH`. Terminating the verified gateway allowed both starts. Repeating session loss and stopping the gateway before `restart` restored both original IDs. |
| C. Last session lost | Both `restart` and `stop` exited 1, leaving the agent active and unavailable. | The socket file still existed. Tmux reported no server. A control session on that same socket allowed `stop` to succeed in both modes. |

Two preliminary Kimi Web launches timed out. A separate supervisor invocation with only the Kimi home raised `KeyError` for `DSH_HOME`. The three measured Web trials supplied an empty DSH directory. The regression tests must omit that workaround.

## Goals / Non-Goals

**Goals**

- Let one execution owner verify and settle the exact predecessor before committing a destructive action or a replacement.
- Keep ordinary discovery read-only. Explicit recovery must distinguish a missing session, a verified server exit, and a failure to inspect.
- Leave the operator a meaningful exit status and a safe retry path when only part of an operation succeeds.

**Non-Goals**

- No automatic repair on `state`, background registry sweeps, or gateway polling. Preserve gateway-only recovery for a verified live body and the existing rules for active work and maintenance.
- No new lifecycle states, cross-host inference, retargeting an ambient server, or replay of prompts. The separate service turn timeout change remains independent.
- No new rules for `agents self`, unrelated action commands, or HTTP result codes.

## Decisions

### 1. Serialize Removal With Competing Lifecycle Operations

In `runtime_cleanup.py`, removal currently deletes the session before the Web checks in `registry_storage.py` validate the manifest. Reversing the order alone would publish retirement even if directory removal failed. Disabling all Web checks would let a stale process change a newer generation.

Use an owner-local operation lock keyed by agent ID outside the removable session and record directories. Have start, restart, stop, rebuild, and removal take the same lock before committing effects and reread their selected generation after acquiring it. Pass ownership through nested operations such as forced stop and stopped revival. Contention returns a busy result. The existing shared maintenance guard alone permits concurrent lifecycle callers and its lock file lives inside the session.

Keep the existing owner admission and manifest guards. Acquire the stable lifecycle lock first, then the owner and gateway or manifest guards as needed. Take the existing registry record lock last for short record checks and commits. Never wait on processes or acquire a manifest lock while holding the registry lock. Reuse locked storage primitives to avoid recursive file locks. Ordinary refresh and cleanup writers must honor a pending removal for the selected record.

For a registered target, use a dedicated removal operation in registry storage.

1. Recheck identity, lifecycle, generation, execution binding, terminal, canonical runtime paths, and available manifest authority, including Web identity. Preserve lexical path containment, symlink handling, and profile checks. After a forced stop, select the verified stopped result again.
2. Before deletion, write an atomic, owner-private removal receipt beside the stable lock. Bind it to the exact stopped record, session root, and retire or purge choice. Include no credentials. A dry run reports the proposed actions without reserving or changing anything.
3. Delete only the verified session. After confirmed absence, compare the current record against the receipt under the record lock. Retire with relaunch disabled and live fields cleared, or purge that exact record. Consume the receipt after success. Keep normal publication and teardown checks in force for every other caller.
4. If deletion fails, report the remaining artifacts and withhold registry success. If registry commit fails after deletion, identify the completed deletion and the command to retry. Only the same action on the unchanged record with a confirmed absent root can finish from the receipt alone. A present root requires fresh ownership checks. A replacement, conflicting receipt, or unverifiable partial directory blocks destructive retry. Already completed actions can discard their own stale receipt without touching a successor.

An absent file cannot substitute for proof of prior deletion. Keep existing manifest-independent cleanup of eligible partial artifacts separate from the right to retire a Web record. Preserve memory, mailbox and Hermes ownership boundaries.

### 2. Prove Server Exit on the Recorded Owner

The existing [tmux requirements](../../specs/tmux-integration-runtime/spec.md) distinguish absence from inspection failure. The [diagnostic contract](../../specs/houmao-mgr-error-diagnostics/spec.md) protects an agent when the probe is inconclusive. A bare `allow_missing_server=True` on active probes would conflate a missing socket path with process death. A live server can lose its socket.

Extend the owner’s saved tmux binding with the server PID and process birth token paired with the concrete socket. Capture these on initial launch and replacement, including starts outside the fresh-launch rollback scope. The launch path already obtains the server PID and verifies process birth for rollback in `backends/tmux_runtime.py`. Validate the exact new session against that server before saving the binding. Keep prepared sessions without a live process distinguishable from live ones. Update the typed manifest and its checked-in schema together.

In `execution/tmux.py`, distinguish an exact missing-server diagnostic for the addressed socket from other checked failures. In owner-side recovery, require the saved startup permission to be explicitly true, the correct managed namespace for `new` or `houmao-default`, a safe socket or verified path absence, and confirmed exit of the saved server process. Use the existing owner namespace validation in non-creating mode and the process-exit checks in `owner_admission.py`. Allow a leftover socket inode only when no server is listening. If an observation is denied, malformed, ambiguous, or inconsistent, retain the unavailable result.

Route selection, pre-mutation rechecks, and authorized forced removal through the same classification in `terminal_recovery.py`. A responding server can still confirm the exact session is missing. If a server or binding changes during the operation, discard the earlier observation and stop before acting against a new target. Only a permitted launch may create a server on the saved address. Never create a control session as part of recovery.

### 3. Separate Predecessor Shutdown From Live Publication

In `runtime.py`, `_detach_gateway_for_controller` currently reaches `ensure_gateway_capability` through a path lookup. That call writes discovery variables before a replacement terminal exists. Suppressing the tmux exception would still leave the old listener and could conceal a conflicting owner.

Use a side-effect-free gateway path lookup and the existing saved attach contract for teardown. Under the gateway lifecycle lock, verify the generation, recorded instance, and execution owner. Persist the gateway process birth token with private current-instance metadata and preserve it on refresh. Before signalling a detached process, check its PID, birth, and binding to the selected gateway root and generation. Use the existing pinned-process helpers and bounded waits. Never signal a PID based solely on a PID file, a port, or an agent name.

A verified gone gateway needs only stale live metadata cleared. For a surviving auxiliary window, require its exact owned terminal handles. Skip terminal writes when the session is absent. Retain desired gateway settings and durable history. Publish the successor’s discovery variables only after its owned terminal exists.

```mermaid
flowchart TD
    A[Verify owner and selected generation] --> B{Terminal evidence}
    B -->|Inconclusive| C[Preserve state and report unavailable]
    B -->|Healthy| D[Existing live lifecycle path]
    B -->|Confirmed loss or degradation| E[Settle the owned gateway and provider]
    E -->|Uncertain| F[Preserve evidence and block replacement]
    E -->|Shutdown verified and manifest usable| G[Commit stopped generation]
    G -->|Stop| H[Return stopped]
    G -->|Restart| I[Start on saved socket and home]
    I -->|Ready| J[Return active with verified successor]
    I -->|Failure| K[Roll back this attempt and report failure]
```

Use this shutdown path in broken-active recovery, forced removal, and stopped startup when a predecessor remains. `managed_agents.py` currently clears the gateway field when composing a stopped record. Clearing that field does not shut down a process. Verify native Web supervisor and child births or the service owner and native process from the saved service descriptor. Use provider shutdown when needed and retain the existing DSH maintenance checks. Missing terminal evidence alone never proves native exit. Preserve the existing explicit refusal when a manifest cannot support revival.

For Web and service revival, retain the predecessor’s plan and identity until shutdown completes. Install the new service identity before acquiring successor resources. Roll back only resources acquired by this attempt, using their captured identities. This avoids calling service termination with an incomplete replacement plan, which emitted a second generation error in the service trial. Preserve the original failure and separately report any cleanup failure. Restore the stopped snapshot only if no newer generation has taken ownership.

### 4. Keep CLI Status Local to Lifecycle Commands

In `srv_ctrl/commands/agents/core.py`, use one result handler for selected-agent `start`, `stop`, and `restart`. Emit once using the existing renderer, then return exit 1 through Click for an unsuccessful action. Changing global `emit` would change unrelated command behavior. Preserve pre-dispatch errors and existing `remove` handling. Test both `main(argv)` and the installed entry point, including the fixture helper’s nonzero-result handling.

### 5. Give the Web Supervisor Explicit Provider Identity

Have the Kimi and DSH invocation writers identify the provider in their private input. In `dsh_web_supervisor.py`, select only that provider’s home for native identity preparation. Validate the selected home before spawning. A missing or unsafe home must leave a redacted failure that the parent surfaces promptly. An alias from `DSH_HOME` to the Kimi home would obscure a provider mismatch and could change ownership on the wrong directory. Update direct supervisor fixtures alongside both producers.

## Risks / Trade-offs

- **Process reuse or obscured process evidence** could target the wrong owner. Require a matching process birth and refuse uncertain checks. Keep process evidence private.
- **Crash between filesystem and registry effects** can leave partial cleanup. Exercise failure injection before deletion, after deletion, and before receipt removal. Refuse reuse of pending evidence after a generation change.
- **A gateway shutdown can contend with its own publication**. Keep registry critical sections short and test concurrent refresh, start, and removal with bounded waits.
- **Stale documentation** currently mentions retired verbs and unconditional retirement. Align the documentation specification with the maintained commands and the registry’s three lifecycle states.

## Migration Plan

Deploy the owner/runtime, schema, Web producers and supervisor together. New executions capture process evidence. Existing records without independent proof retain conservative inspection behavior when their server is unreachable. No migration infers ownership from a dead socket or a missing manifest.

Update scripts that treated all rendered actions as successful to consume JSON even on exit 1. Before reverting the release, finish pending removals and stop affected new-format runtimes with the matching owner version. Do not assume an older strict reader accepts new fields.
