# Shared Registry Discovery And Cleanup

This page explains the operator-facing behavior of the shared registry: when the runtime uses it for name-based discovery, how fallback interacts with tmux-local pointers, and what `houmao-mgr admin cleanup registry` actually removes.

## Mental Model

The runtime does not lead with the shared registry. It leads with tmux-local discovery and uses the registry as the recovery path when tmux-local pointers are missing or stale.

That gives the current tmux session environment first say when it is healthy, while still letting the runtime recover sessions that live under different runtime roots.

For live gateway recovery, the registry remains only a locator layer: it helps the runtime recover `runtime.manifest_path`, after which the runtime derives the session root and treats `gateway/run/current-instance.json` as the authoritative local live-gateway record.

## Name-Based Discovery Order

For name-addressed tmux-backed live control such as `houmao-mgr agents single --agent-name <name> control prompt`, scoped gateway `send-keys`, scoped mail, and selected-agent `stop`, the current order is:

1. normalize the input to canonical `HOUMAO-...` form,
2. try tmux-local discovery first,
3. fall back to the shared registry when tmux-local discovery is unavailable,
4. validate the resolved manifest and agent-definition pointers before resuming control.

Path-like manifest identities do not use the shared registry. They go straight to the addressed `manifest.json`. `start`, `project agents rebuild`, `remove`, and `cleanup logs|mailbox` are the managed-agent commands that intentionally address `stopped` sessions: they prefer a matching lifecycle registry record when one exists and scan the effective runtime root for exactly one stopped manifest only as a migration fallback when no matching lifecycle record exists. Other live-control commands do not use stopped manifests as targets.

## Stopped Lifecycle Records And Migration Fallback

For current releases, the expected stopped-session path is lifecycle-aware:

1. `project agents create` (with `stop_reason = "created"`) and `agents single ... stop` (with `stop_reason = "operator_stop"`) publish a `stopped` registry record (`relaunchable = true`) instead of leaving an untracked home or deleting the registry entry.
2. `project agents rebuild --agent-id <id>` updates a `stopped` home in place (`stop_reason = "rebuilt"`), and `agents single ... start` targets that `stopped` record directly to activate the same managed-agent identity (`stopped -> active`).
3. `agents single ... remove` targets that `stopped` record directly to delete its session envelope and retire it (`retired`, `relaunchable = false`) by default or delete the record with `--purge`.

The runtime-root stopped-manifest scan is still maintained for older stopped sessions that predate lifecycle-aware registry persistence. It is intentionally bounded: exactly one stopped manifest must match the requested identity or the command fails explicitly.

## What Counts As Fallback-Eligible

The shared registry is used when tmux-local discovery cannot give the runtime a valid target.

Current fallback-eligible cases include:

- the tmux session does not exist,
- `HOUMAO_MANIFEST_PATH` is missing or blank,
- `HOUMAO_MANIFEST_PATH` points to a missing manifest,
- `HOUMAO_NATIVE_AGENT_ROOT` is missing or blank,
- `HOUMAO_NATIVE_AGENT_ROOT` points to a missing directory.

Hard mismatches still fail fast instead of silently falling back:

- a manifest whose persisted tmux session identity does not match the addressed agent,
- a non-tmux-backed manifest reached through name-based resolution,
- explicitly invalid absolute-path requirements after a fresh registry record is loaded.

## Discovery Fallback Walkthrough

```mermaid
sequenceDiagram
    participant Op as Operator
    participant CLI as Runtime CLI
    participant TM as tmux<br/>discovery
    participant RG as Shared<br/>registry
    participant MF as manifest.json
    Op->>CLI: houmao-mgr agents single<br/>--agent-name gpu prompt
    CLI->>TM: resolve manifest +<br/>agent_def_dir
    alt tmux pointers valid
        TM-->>CLI: resolved pointers
    else tmux missing or stale
        CLI->>RG: load fresh record<br/>for HOUMAO-gpu
        alt fresh record found
            RG-->>CLI: manifest_path +<br/>agent_def_dir
        else no fresh record
            RG-->>CLI: stale or missing
        end
    end
    CLI->>MF: validate backend +<br/>tmux session identity
    MF-->>CLI: resolved target or error
```

The key idea is that registry fallback still ends with manifest validation. The registry helps the runtime find the candidate session; it does not skip the final integrity checks.

## Operator Examples

Use canonical or unprefixed names interchangeably:

```bash
pixi run houmao-mgr agents single --agent-name gpu control prompt \
  --prompt "Summarize the current plan"

pixi run houmao-mgr agents single --agent-name gpu stop
```

Use an explicit registry root for isolated environments:

```bash
HOUMAO_GLOBAL_REGISTRY_DIR=/abs/path/tmp/registry \
pixi run houmao-mgr agents single --agent-name gpu control prompt \
  --prompt "hello"
```

### Low-level access

The underlying runtime module CLI still works for advanced targeting or scripting. Use `houmao-mgr agents` for standard operator work and the raw module only when you need manifest-path control or features not yet surfaced by the managed-agent commands.

```bash
pixi run python -m houmao.agents.realm_controller send-prompt \
  --agent-identity gpu \
  --prompt "Summarize the current plan"

pixi run python -m houmao.agents.realm_controller stop-session \
  --agent-identity HOUMAO-gpu
```

## Removal And Cleanup Semantics

For managed-agent removal and maintenance commands:

- `agents single ... remove` prefers lifecycle registry records over runtime-root scans,
- `agents single ... remove` deletes the session envelope and retires `stopped` records by default (`retired`, `relaunchable = false`) while preserving managed memory,
- `agents single ... remove --purge` deletes the lifecycle record completely after removing the runtime artifacts; `agents single ... remove --force --purge` stops a live or confirmed broken active session first (verifying the current generation and recorded owner socket) before removing artifacts and deleting the record. [Degraded and Stale Active Recovery](../../run-phase/degraded-stale-recovery.md)
- `agents single ... cleanup logs` and `agents single ... cleanup mailbox` preserve the lifecycle record,
- default `remove` (without `--force`) requires a `stopped` or `retired` record.

`houmao-mgr admin cleanup registry` is the operator-facing janitor for stale `live_agents/` directories.

Default behavior:

- scan the effective `live_agents/` directory,
- remove directories whose `record.json` is missing,
- remove directories whose `record.json` is malformed,
- remove directories whose record lease expired longer ago than the grace period,
- classify a lease-fresh record as stale when a completed query confirms the session is absent on its recorded owner's socket,
- preserve a lease-fresh record when its session is present or owner terminal inspection is unavailable,
- accept `--no-tmux-check` when you intentionally want lease-only cleanup for tmux-backed records,
- preserve other fresh directories,
- continue past per-directory removal failures and report them separately,
- report one structured cleanup payload with `scope`, `resolution`, `planned_actions`, `applied_actions`, `blocked_actions`, `preserved_actions`, and summary counters.

By default, plain and fancy output render populated cleanup buckets line by line so operators can see the exact path, artifact kind, and reason for each action. Use `--print-json` when you need the full structured payload for tooling or scripting.

Examples:

```bash
pixi run houmao-mgr admin cleanup registry
pixi run houmao-mgr admin cleanup registry --grace-seconds 0 --dry-run
pixi run houmao-mgr admin cleanup registry --no-tmux-check
```

Representative result:

```json
{
  "dry_run": true,
  "grace_seconds": 0,
  "planned_agent_ids": ["<dead-tmux-agent-id>"],
  "planned_actions": [
    {
      "artifact_kind": "registry_live_agent_record",
      "details": {
        "agent_id": "<dead-tmux-agent-id>"
      },
      "path": "/abs/path/registry/live_agents/<dead-tmux-agent-id>",
      "proposed_action": "remove",
      "reason": "local tmux liveness probe found no owning session"
    }
  ],
  "preserved_agent_ids": ["<live-tmux-agent-id>"],
  "probe_local_tmux": true,
  "registry_root": "/abs/path/registry",
  "resolution": {
    "authority": "registry_root",
    "probe_local_tmux": true
  },
  "scope": {
    "grace_seconds": 0,
    "kind": "registry_cleanup",
    "registry_root": "/abs/path/registry"
  },
  "summary": {
    "applied_count": 0,
    "blocked_count": 0,
    "failed_count": 0,
    "planned_count": 1,
    "preserved_count": 1,
    "removed_count": 0
  }
}
```

Interpret the buckets like this:

- `planned_actions` and `planned_agent_ids`: stale state that would be deleted when `--dry-run` is removed,
- `applied_actions` and `removed_agent_ids`: stale state that was successfully deleted,
- `preserved_agent_ids`: directories that still represent fresh live records,
- `blocked_actions` and `failed_agent_ids`: stale directories that cleanup wanted to delete but could not remove.

## Cleanup Walkthrough

```mermaid
sequenceDiagram
    participant Op as Operator
    participant CLI as Runtime CLI
    participant RG as live_agents/
    Op->>CLI: admin cleanup registry<br/>--grace-seconds 0 --dry-run
    CLI->>RG: scan candidate dirs
    loop each directory
        CLI->>RG: read record.json
        alt missing, malformed, expired,<br/>or tmux probe says stale
            CLI-->>Op: plan remove or remove
        else fresh
            RG-->>CLI: preserve directory
        end
    end
    CLI-->>Op: structured cleanup payload
```

## Current Implementation Notes

Executor-managed routing locators are separate from the `live_agents/` cleanup scan. Missing caller-local tmux sessions or a failed owner connection do not make an `executor_agents/` entry stale. To remove only a routing entry, use `houmao-mgr admin executors forget --agent-id <id>`. To recover failed operator publication after admitted owner birth, use `houmao-mgr admin executors reconcile --executor <name> --agent-id <id>`. Both preserve owner runtime state; reconciliation verifies the captured execution authority before publication. See [execution contexts](../../run-phase/execution-contexts.md).

- `houmao-mgr admin cleanup registry` probes tmux-backed records locally by default; use `--no-tmux-check` when you intentionally want lease-only cleanup.
- A malformed record is treated as stale for lookup and as removable for cleanup.
- The cleanup command uses the same effective root-resolution logic as publication and lookup, so `HOUMAO_GLOBAL_REGISTRY_DIR` changes all three paths together.
- The supported native cleanup path is `houmao-mgr admin cleanup registry`; `admin cleanup-registry` is retired from the native `houmao-mgr` admin tree.

## Source References

- [`src/houmao/agents/realm_controller/cli.py`](../../../../src/houmao/agents/realm_controller/cli.py)
- [`src/houmao/agents/realm_controller/registry_storage.py`](../../../../src/houmao/agents/realm_controller/registry_storage.py)
- [`src/houmao/agents/realm_controller/runtime.py`](../../../../src/houmao/agents/realm_controller/runtime.py)
- [`tests/unit/agents/realm_controller/test_registry_storage.py`](../../../../tests/unit/agents/realm_controller/test_registry_storage.py)
- [`tests/unit/agents/realm_controller/test_runtime_agent_identity.py`](../../../../tests/unit/agents/realm_controller/test_runtime_agent_identity.py)
