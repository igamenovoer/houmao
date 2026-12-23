# Design

## Context

See [proposal.md](proposal.md#why) for motivation and scope. In the current codebase, `houmao-mgr project agents launch` ([project_easy.py](../../../src/houmao/srv_ctrl/commands/project_easy.py)) validates a `ProjectLaunchRequest` ([launch_request.py](../../../src/houmao/project/launch_request.py)) and delegates to `launch_managed_agent_locally()` ([core.py](../../../src/houmao/srv_ctrl/commands/agents/core.py)). That function resolves all five launch-profile layers, allocates managed identity, seeds memory, prepares Agent Definition instance state and private workspaces, composes the effective prompt, calls `build_brain_home()`, and then unconditionally calls `start_runtime_session()` ([runtime.py](../../../src/houmao/agents/realm_controller/runtime.py)).

Separately, Houmao already supports reviving a stopped managed agent without rebuilding its home via `RuntimeSessionController.revive_stopped_session()` ([runtime.py](../../../src/houmao/agents/realm_controller/runtime.py)) across `_STOPPED_SESSION_RELAUNCH_BACKENDS` (every maintained tmux-backed TUI, headless, structured TUI, service, and Web backend). Prepared-but-unstarted agents align directly with this stopped-and-relaunchable lifecycle contract.

## Goals / Non-Goals

**Goals:**

- Split home/session materialization from live process startup inside the managed launch path so `project agents launch --no-start` runs the full birth pipeline without starting tmux, a provider process, or a gateway listener.
- Persist enough non-live session, gateway, mailbox, and planned tmux metadata that `agents single --agent-id <id> relaunch` starts the prepared agent cleanly as its first live generation, and `project agents launch --agent-id <id> --reuse-home` can refresh and start (or re-prepare) the same home.
- Reuse the existing registry schema v5 stopped-lifecycle contract (`state = "stopped"`, `relaunchable = true`, `stop_reason = "prepared"`) so discovery, inspection, cleanup, Hermes profile ownership, and `--executor` locators work uniformly.

**Non-Goals:**

- Adding a new top-level `project agents prepare` verb or multi-profile batch preparation CLI in this change.
- Introducing a registry schema v6 enum (`lifecycle.state = "prepared"`).
- Allowing `--no-start` to tear down a live agent (`--force`) or persist ephemeral one-off `--env-set` overrides into durable relaunch inputs.
- Supporting prepared-home revival for retired `cao_rest` or `houmao_server_rest` backends.

## Architecture Overview

```mermaid
flowchart TB
    CLI["project agents launch --no-start"] --> REQ["ProjectLaunchRequest (no_start=true)"]
    REQ -->|"--executor set"| EXEC["launch_with_executor -> owner _launch"]
    REQ -->|"local"| LOCAL["launch_project_agent"]
    EXEC --> LOCAL
    LOCAL --> MAT["Phase A: materialize inputs & build_brain_home()"]
    MAT --> PREP["prepare_runtime_session()"]
    PREP --> DISK["Write session_manifest.json (has_started=false, native_surface=null) + gateway desired-config.json"]
    PREP --> REG["Publish registry record (state=stopped, relaunchable=true, stop_reason=prepared)"]
    REG --> LATER1["Later: agents single --agent-id ID relaunch -> revive_stopped_session()"]
    REG --> LATER2["Later: project agents launch --agent-id ID --reuse-home"]
    LATER1 --> LIVE["Live tmux + provider + gateway (state=active, has_started=true)"]
    LATER2 --> LIVE
```

## Decisions

### 1. Represent Prepared Agents Using Existing `stopped` Lifecycle With `stop_reason = "prepared"`

Use `RegistryLifecycleV1(state="stopped", relaunchable=True, state_updated_at=now, stopped_at=now, stop_reason="prepared")` with `liveness=None`, `gateway=None`, and `native_surface=None`.

- **Rationale:** Every existing reader (`agents global list --state stopped|all`, `resolve_relaunchable_managed_agent_record_by_agent_id()`, `resolve_cleanup_managed_agent_record_by_agent_id()`, `agents single ... home|state|relaunch|cleanup`, `houmao-passive-server`, and `--executor` reconciliation) already handles stopped relaunchable records without schema migration.
- **Alternative considered:** Adding `"prepared"` to `LifecycleState` (registry schema v6) with `stopped_at=None`. Rejected because it forces a cross-cutting schema bump across registry storage, passive-server models, JSON schemas, and listing filters for behavior that operationally matches a stopped relaunchable agent.

### 2. Add `prepare_runtime_session()` Alongside `start_runtime_session()`

Factor the shared non-live setup of `start_runtime_session()` (manifest loading, mode/backend validation, role prompt resolution, mailbox resolution, execution binding, launch plan composition, session root allocation, and `persist_runtime_launch_inputs()`) into a shared helper used by both `start_runtime_session()` and a new `prepare_runtime_session()`.

- **What `prepare_runtime_session()` persists:**
  - `session_manifest.json` with a prepared `backend_state`, `runtime.has_started = False`, `native_surface = None`, planned `tmux` section (`session_name`, `socket_path`, `server_allow_start`, `primary_window_index = "0"`, `primary_window_id = None`, `primary_pane_id = None`), `gateway_mode`, optional `gateway_admin_seed`, and resolved `launch_plan.mailboxes`.
  - For `gateway_mode == "managed"`, call `ensure_gateway_capability()` to write `gateway_manifest.json`, persist `gateway/desired-config.json` (carrying `desired_host`, `desired_port`, `desired_execution_mode`, `desired_plugins`, `desired_access_config`, and `desired_tui_tracking_timings` via the same storage helpers used by `_start_gateway()`), and seed any launch-profile mail-notifier appendix into `queue.sqlite`. Omit `current-instance.json`, `attach.json`, `gateway.pid`, and `relaunch-continuity.json`.
  - Publish the stopped relaunchable registry record only after manifest and gateway desired-config writes succeed. On any failure before completion, skip registry publication and reuse `_settle_failed_hermes_build()` for Hermes rollback.
- **Alternative considered:** Adding a `start: bool` branch directly throughout `start_runtime_session()`. Rejected because `start_runtime_session()` already mixes backend construction, hook activation, tmux adoption, and live gateway attach; keeping a dedicated `prepare_runtime_session()` over shared setup helpers makes the non-live guarantee auditable and prevents accidental process spawns.

### 3. Allow Prepared `native_surface = None` and Minimal `backend_state` in `session_manifest.v4`

Update `manifest.py` so `SessionManifestRequest` accepts `prepared_not_started: bool = False` (or derives it from `runtime.has_started = False`):

- `_build_manifest_native_surface()` returns `None` whenever `has_started` is `False`, including `mode == "web"` (which currently raises when `web_identity` is absent) and TUI backends (which currently emit `TerminalNativeSurfaceV1` whenever `tmux_session_name` is non-empty).
- `write_session_manifest()` allows the first transition from a prepared Web manifest (`current["backend_state"].get("web_identity") is None` and `has_started is False`) to a live Web manifest (`proposed` carrying its initial `web_identity` and `has_started = True`), while keeping strict immutability checks on all live-to-live transitions.
- Each backend in `_STOPPED_SESSION_RELAUNCH_BACKENDS` (`local_interactive`, `*_headless`, `codex_app_server_tui`, `hermes_tui`, `dsh_web`, `kimi_web`, and `service` backends) provides a clean prepared `backend_state` factory and accepts that state in `_create_backend_session(..., stopped_revival=True)` so `revive_stopped_session()` constructs the first live tmux session, web server, or service daemon cleanly.

### 4. Enforce First-Launch Chat-Session Semantics on Initial Revival

Persist `runtime.has_started: bool = True` by default on session manifests (preserving full compatibility with existing manifests that omit the field) and set `runtime.has_started = False` during `prepare_runtime_session()`.

- In `revive_stopped_session()`, when `not manifest.runtime.has_started` and the caller did not pass an explicit `--chat-session-mode`, resolve `effective_chat_session` to fresh first launch (`mode="new"`) instead of applying the launch profile's stored `relaunch.chat_session` policy (`tool_last_or_new` or `exact`).
- Because `relaunch-continuity.json` is absent for prepared sessions, `_recover_original_gateway()` is skipped cleanly and `_finish_gateway_relaunch()` starts the gateway from `gateway/desired-config.json`.
- Once the initial revival succeeds, `has_started` flips to `True` in the persisted manifest; every subsequent stop and relaunch follows normal relaunch semantics.

### 5. Option Validation, Completion Rendering, and `--executor` Integration

- **Request validation (`ProjectLaunchRequest.validate_combinations()`):** Add `no_start: bool = False`. Reject `no_start` combined with `force_mode is not None` or non-empty `env_set` before any project or runtime mutation. Allow `no_start` combined with `reuse_home=True` (refreshes an existing stopped preserved home without starting it), `no_gateway=True`, all gateway configuration flags, `tmux_server` selectors, and `--executor`.
- **Tmux resolution without startup:** `resolve_tmux_server()` already avoids starting tmux for `None`, `user-default`, `houmao-default`, and `new`, and only probes reachability for `socket` (`allow_start=False`). Validate the tmux selector during `--no-start` preflight without invoking `prepare_tmux_start_path()` or any session-creation command.
- **Completion output (`build_local_launch_completion()` and `render_local_launch_completion()`):** Report `status = "Managed agent prepared (not started)"`, `lifecycle_state = "stopped"`, `stop_reason = "prepared"`, `native_surface = None`, `home_path`, `manifest_path`, and concrete start-later hints (`houmao-mgr agents single --agent-id <id> relaunch` and `houmao-mgr project agents launch ... --reuse-home`). Never perform interactive tmux auto-attach when `no_start` is true.
- **Executor delegation (`execution/router.py`):** In `launch_with_executor()`, guard Web `WebNativeSurfaceV1` validation with `if locator.mode == "web" and result.get("native_surface") is not None:` so a prepared Web agent publishes its `ExecutorAgentLocatorV1` cleanly with `native_surface = None`, while keeping `terminal_handoff` omitted when no live TUI surface exists.

## Risks / Trade-offs

- **Backend state drift across 6 backend families** -> Centralize prepared-state construction in a single helper matched against `_STOPPED_SESSION_RELAUNCH_BACKENDS` and add unit + integration coverage exercising prepare-then-relaunch across TUI, headless, service, and Web modes.
- **Gateway desired-config drift between prepare and live start** -> Share one helper for persisting `GatewayDesiredConfigV1` (including plugin config, access config, host/port, execution mode, and TUI tracking timings) between `prepare_runtime_session()` and `_start_gateway()` so fields cannot diverge.
- **Partial preparation leaving orphan Hermes profiles or agent-definition instance state** -> Validate all inputs and predecessor rules before mutating disk, write the registry record last, and trigger `_settle_failed_hermes_build()` on any failure between `build_brain_home()` and registry commit.
- **Operators mistaking `stopped` for a crashed agent** -> Surface `stop_reason = "prepared"` explicitly in launch completion output, `agents global list --state stopped|all`, and `agents single ... state` so never-started prepared agents remain clearly distinguishable from stopped or crashed sessions.
