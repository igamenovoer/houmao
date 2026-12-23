# Design

## Context

See [proposal.md](proposal.md#why) for motivation. Today `houmao-mgr project agents launch` ([project_easy.py](../../../src/houmao/srv_ctrl/commands/project_easy.py)) unconditionally builds a home and starts live processes via `launch_managed_agent_locally()` ([core.py](../../../src/houmao/srv_ctrl/commands/agents/core.py)) and `start_runtime_session()` ([runtime.py](../../../src/houmao/agents/realm_controller/runtime.py)). Historical `joined_tmux` support left overlapping verbs (`agents single/self relaunch`, `project agents launch --reuse-home`, `project agents launch --force keep-stale|clean`, and `agents single ... cleanup session`) plus an unused `relaunching` enum value in [registry_models.py](../../../src/houmao/agents/realm_controller/registry_models.py).

Meanwhile, Houmao already implements stopped-session revival across all maintained local tmux-backed backends (`_STOPPED_SESSION_RELAUNCH_BACKENDS`) via `RuntimeSessionController.revive_stopped_session()`. Unifying the CLI and runtime around an explicit home-vs-process split lets pre-start materialization, stopped-home rebuilds, and runtime process control compose cleanly with zero overlapping transitions.

## Goals / Non-Goals

**Goals:**

- Establish a strict boundary between **project-scoped home verbs** (`project agents create`, `launch`, `rebuild`) and **agent-scoped process verbs** (`agents single ... start`, `stop`, `restart`, `remove`; `agents self restart`).
- Keep persisted registry states minimal (`active`, `stopped`, `retired`) by removing unused `relaunching`, representing freshly created and rebuilt agents as `stopped` (`relaunchable = true`) with explicit `stop_reason` (`"created"`, `"rebuilt"`, `"operator_stop"`).
- Preserve `agent_id`, provider-local history, memory, and session/gateway continuity across `rebuild` and `start`/`restart` cycles.
- Route `create`, `rebuild`, `start`, `restart`, and `remove` cleanly through `--executor` without caller-local preparation or requiring a live `native_surface` before first start.

**Non-Goals:**

- Keeping backward-compatibility shims for retired `relaunch`, `launch --reuse-home`, `launch --force`, `cleanup session`, or `LifecycleState = "relaunching"` (per repository development status; emit clear migration errors instead).
- Changing `agents single/self refresh` (live in-place native skill/MCP reload) or `agents single ... cleanup logs|mailbox`.
- Adding multi-profile batch `create` in this change (single-agent `create` establishes the clean primitive first).
- Renaming `active` to `running` in existing registry or passive-server JSON contracts.

## State and Command Architecture

```mermaid
stateDiagram-v2
    [*] --> stopped: project agents create
    [*] --> active: project agents launch (create + start)
    stopped --> stopped: project agents rebuild
    stopped --> active: agents single ... start
    active --> stopped: agents single ... stop
    active --> active: agents single/self ... restart
    stopped --> retired: agents single ... remove
    active --> retired: agents single ... remove --force
    stopped --> [*]: agents single ... remove --purge
    retired --> [*]: agents single ... remove --purge
    active --> [*]: agents single ... remove --force --purge
```

## Decisions

### 1. Separate Project Home Verbs From Agent Process Verbs

- **Project scope (`src/houmao/srv_ctrl/commands/project_easy.py`):**
  - `project agents create`: accepts `--profile` or `--specialist` plus birth-time, gateway, mailbox, mode, tmux, and `--executor` options; rejects `--env-set` (one-off live-generation env cannot persist into durable relaunch inputs); runs `prepare_runtime_session()` and publishes `stopped` (`stop_reason = "created"`).
  - `project agents launch`: fresh birth only (`create` + `start`). Removes `--reuse-home` and `--force`, rejecting both with explicit migration guidance (`rebuild` + `start` or `remove --force --purge` + `launch`), and fails if `agent_id` already exists.
  - `project agents rebuild --agent-id <id>`: accepts `--profile` or `--specialist` plus birth-time/gateway overrides; rejects `--env-set` and any non-`stopped` target; validates same runtime root and tool family; calls `rebuild_stopped_session()` to re-project Houmao-managed home files in place while preserving provider-local state, memory, `agent_id`, and session/gateway continuity; leaves the agent `stopped` (`stop_reason = "rebuilt"`).
- **Agent scope (`src/houmao/srv_ctrl/commands/agents/core.py`):**
  - `agents single ... start`: strictly `stopped -> active`. Rejects healthy `active` records (directing to `restart`) and `retired` records. Accepts `--chat-session-mode` / `--chat-session-id`.
  - `agents single ... restart`: strictly `active` (healthy, `degraded_missing_primary`, or `stale_missing_session`) `-> active`. Preserves live-body gateway-only recovery (`_recover_original_gateway()`), degraded primary rebuild, stale manifest revival, `--full`, and `--chat-session-mode` / `--chat-session-id`.
  - `agents self restart`: active current-session refresh only (replacing `agents self relaunch`).
  - `agents single ... remove`: replaces `agents single ... cleanup session`. Retires stopped records by default (`stop_reason = "removed"` if not already stopped), deletes the registry entry on `--purge`, stops healthy or broken `active` sessions first on `--force`, supports `--dry-run`, and preserves managed memory.
  - Register retired-leaf errors for `agents single ... relaunch`, `agents self relaunch`, and `agents single ... cleanup session` pointing directly to the replacement commands.
- **Alternative considered:** Keeping `relaunch` and adding `--no-start` to `project agents launch`. Rejected because retaining two `stopped -> active` paths (`relaunch` vs. `--reuse-home`) and a dual-mode `--force` flag perpetuates operator confusion.

### 2. Narrow `LifecycleState` to `active`, `stopped`, and `retired`

Remove `"relaunching"` from `LifecycleState` in [registry_models.py](../../../src/houmao/agents/realm_controller/registry_models.py), [registry_storage.py](../../../src/houmao/agents/realm_controller/registry_storage.py), `server/models.py`, `srv_ctrl/commands/agents/core.py`, `srv_ctrl/commands/managed_agents.py`, `srv_ctrl/commands/runtime_cleanup.py`, and registry JSON schemas (`managed_agent_registry_record.v5.schema.json`, `external_managed_agent_registry_record.v1.schema.json`).

- **Rationale:** Nothing in the runtime publishes `"relaunching"`. Keeping `active`, `stopped`, and `retired` gives a 3-state model where `stop_reason` (`"created"`, `"operator_stop"`, `"rebuilt"`, `"removed"`) distinguishes idle origins without bumping registry schema versions or breaking `houmao-passive-server` consumers.

### 3. Factor Shared Non-Live Preparation and In-Place Rebuild in `runtime.py`

Split the non-live setup inside `start_runtime_session()` (manifest loading, run-mode and backend validation, role prompt resolution, mailbox resolution, execution binding, launch plan composition, session root allocation, and `persist_runtime_launch_inputs()`) into a shared setup helper backing three clean entrypoints:

- `prepare_runtime_session()`: writes `session_manifest.json` (`runtime.has_started = False`, `native_surface = None`, prepared `backend_state`, planned `tmux` binding, resolved `mailboxes`, `gateway_mode`, optional `gateway_admin_seed`), writes `gateway_manifest.json` + `gateway/desired-config.json` + optional mail-notifier appendix when `gateway_mode == "managed"` (via a shared helper with `_start_gateway()`, omitting `current-instance.json`, `attach.json`, `gateway.pid`, and `relaunch-continuity.json`), and publishes the `stopped` (`stop_reason = "created"`) registry record last. On partial failure, skips registry publication and triggers `_settle_failed_hermes_build()`.
- `rebuild_stopped_session()`: locks the existing `stopped` agent's session manifest, re-projects Houmao-managed home files onto the preserved `home_id` (`build_brain_home(..., reuse_home=True)`), updates `session_manifest.json` in place with the refreshed launch plan, effective prompt, and `gateway_admin_seed` (preserving `runtime.has_started`, `agent_id`, `session_root`, `queue.sqlite`, and gateway access files), merges explicitly supplied gateway desired-config overrides into `gateway/desired-config.json` while preserving unspecified saved settings, and refreshes the `stopped` registry record (`stop_reason = "rebuilt"`).
- `start_runtime_session()`: remains the fresh-birth path called by `project agents launch` (or composes `prepare` + live startup).

### 4. Prepared Manifest, Backend States, and First-Start Chat Policy

- Add optional `runtime.has_started: bool = True` to `session_manifest.v4` (defaulting to `True` for backward compatibility with pre-existing manifests on disk, and set to `False` by `prepare_runtime_session()`).
- Update `_build_manifest_native_surface()` in [manifest.py](../../../src/houmao/agents/realm_controller/manifest.py) to return `None` when `has_started` is `False` (including `mode == "web"` and TUI backends). Update `write_session_manifest()` to permit the initial prepared-to-live Web transition (`current.web_identity is None` and `has_started is False` -> live `web_identity` and `has_started is True`) while keeping strict immutability on all subsequent live writes.
- Centralize prepared `backend_state` construction for every backend in `_STOPPED_SESSION_RELAUNCH_BACKENDS` (`local_interactive`, `*_headless`, `codex_app_server_tui`, `hermes_tui`, `dsh_web`, `kimi_web`, `service_runtime`) and ensure `_create_backend_session(..., stopped_revival=True)` accepts prepared state cleanly.
- In `revive_stopped_session()` (invoked by `agents single ... start`), when `not manifest.runtime.has_started` and no explicit `--chat-session-mode` was supplied, force `effective_chat_session` to fresh first launch (`mode = "new"`) rather than firing the launch profile's stored restart chat-session policy. Flip `has_started = True` once startup succeeds.
- Keep `gateway_service.py`'s automatic pane-recovery call aligned with the internal `restart` method (`controller.restart()`).

### 5. Execution Delegation and Completion Rendering

- Extend `ExecutionOperation` ([execution/models.py](../../../src/houmao/execution/models.py)), `execution/arguments.py`, `execution/application.py`, and `execution/router.py` so `--executor` delegates `create`, `rebuild`, `start`, `restart`, and `remove` directly to the admitted execution owner (retiring `"relaunch"` and `"cleanup"` session-mode dispatch).
- In `launch_with_executor()` / `create_with_executor()`, guard `WebNativeSurfaceV1` validation with `if locator.mode == "web" and result.get("native_surface") is not None:` so delegated `create` publishes `ExecutorAgentLocatorV1` cleanly before first start, and omit `terminal_handoff` / `attach_command` whenever the result is `stopped`.
- In `render_local_launch_completion()`, emit clear created/rebuilt summaries with `agent_id`, `home_path`, `manifest_path`, `lifecycle_state = "stopped"`, `stop_reason`, and the concrete `houmao-mgr agents single --agent-id <id> start` next step, never auto-attaching to tmux.

## Risks / Trade-offs

- **Wide touch surface from retiring `relaunch`, `--reuse-home`, `--force`, and `cleanup session`** -> Audit all references across `src/houmao/`, `tests/`, `docs/`, and packaged system skills (`src/houmao/agents/assets/system_skills/`) in dedicated task groups and verify via `git grep` + full test suite.
- **Preserving `session_root` and gateway continuity during `rebuild` if `--mode` or `--no-gateway` changes** -> Define explicit compatibility rules in `rebuild_stopped_session()`: switching `--mode` (for example `tui` <-> `headless` or `service`) within the same tool updates the session manifest's `mode`/`backend` and prepared `backend_state` cleanly, while changing `gateway_mode` (`managed` <-> `bare`) is rejected explicitly on `rebuild` (consistent with `manifest.py`'s immutable `gateway_mode` rule; operators use `remove` + `create`/`launch` to switch `gateway_mode`).
- **Gateway desired-config drift between `create`, `rebuild`, and `start`** -> Share one `GatewayDesiredConfigV1` persistence helper across `prepare_runtime_session()`, `rebuild_stopped_session()`, and `_start_gateway()`.
- **Partial `create` or `rebuild` leaving corrupted state or leaked Hermes profiles** -> Validate all inputs and target compatibility before mutating disk, write the registry record last, and roll back fresh Hermes profiles via `_settle_failed_hermes_build()` on `create` failure.

## Migration Plan

1. No automatic migration of old CLI scripts or deprecated `relaunching` records is required (active unstable development).
2. Retired CLI entrypoints (`agents single/self relaunch`, `agents single ... cleanup session`, `project agents launch --reuse-home`, and `project agents launch --force`) fail explicitly with actionable guidance naming `create`, `rebuild`, `start`, `restart`, or `remove`.
3. Pre-existing session manifests lacking `runtime.has_started` default to `has_started = True` on read so existing stopped agents continue to start with normal continuation semantics.
