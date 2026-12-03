# Codex App-Server Service

Select `--mode service` with Codex CLI 0.169.0 or later. Houmao starts a private `codex app-server --listen stdio://` child in the selected workspace and `CODEX_HOME`. It verifies the native handshake, peer version, and private home before binding one conversation thread and publishing readiness. The provider and its model come from the managed home and launch configuration. [Run Modes and Backends](backends.md)

```bash
houmao-mgr project agents launch --profile codex-lab --mode service
houmao-mgr agents single --agent-id "$agent_id" control prompt --text 'Inspect the current workspace.'
houmao-mgr agents single --agent-id "$agent_id" state
```

## Startup Permissions

Service startup uses the same `tool_params.approval_policy` and `tool_params.sandbox_mode` settings as Codex CLI modes. For example, this profile requests a read-only sandbox with the unattended default approval policy (`never`).

```yaml
tool_params:
  sandbox_mode: read-only
```

With `as_is`, omitted fields follow the native baseline. Houmao sends the resolved settings to `thread/start` or `thread/resume` and verifies the effective native policy before declaring the owner ready. [Codex permission settings](backends.md#codex_headless).

## Request State

The manager, signed gateway and AG-UI use the same owner reservation. Codex's `turn/start` acknowledgment identifies the accepted native turn. While the turn runs, Houmao projects correlated item-start, item-completion, reasoning, and assistant-delta notifications into live `ServiceTurnActivityV1` observations without exposing raw tool inputs or outputs. The owner matches `turn/completed` against that thread and turn before reporting a final outcome. Service turns default to unbounded execution budgets while the app-server connection stays healthy; if a caller configures `turn_timeout_seconds` or `inactivity_timeout_seconds` and it expires, the adapter sends `turn/interrupt` for the verified thread and turn first and settles cleanly as `interrupted` before degrading to `uncertain`. It preserves partial assistant output when the turn fails or is interrupted. If the connection disappears before that outcome, use the exact managed request to inspect the retained evidence.

The native approval policy applies to the whole service. The owner declines requests that need a human answer. Service mode exposes no browser or terminal handoff. Use the launch profile to select the model and reasoning settings. The service does not expose per-request overrides.

Qualified managed usage comes from the native rollout's response records for the exact turn. The authenticated gateway and passive server return those records by managed request ID. The collector waits for the corresponding rollout boundary before finalizing usage. [Usage Records](usage-records.md)

## CCCC Model-Input Evidence

To observe when an addressed CCCC message reaches the model through a command result, set `CODEX_ROLLOUT_TRACE_ROOT` in the launch environment to an existing owner-private directory. Codex writes native traces to that directory, including prompt and tool content. The gateway checks successful provider requests for the current service incarnation and shares only matching evidence IDs with the plugin. Supported compressed trace bundles require the local `zstd` executable. Missing, incomplete, oversized, or unsupported native evidence leaves the presentation milestone unknown.

## Exact Resume

A failed gateway limits the managed agent to saved observations until relaunch. `interrupt` targets the current turn on the recorded thread. Stop closes the owned process. Exact relaunch establishes a new service incarnation after verifying the saved native thread and its workspace in the private home.

```bash
houmao-mgr agents single --agent-id "$agent_id" stop
houmao-mgr agents single --agent-id "$agent_id" relaunch \
  --chat-session-mode exact --chat-session-id "$native_thread_id"
```

Retired app-server manifests require a fresh managed launch. The current owner proves its identity through its saved incarnation, generation, native thread, and private channel. [Gateway Access and Enrollment](../gateway/operations/access.md).
