# Proposal

## Why

Houmao currently lacks a clean way to materialize launch-profile homes without starting live processes, while at the same time exposing four overlapping lifecycle mechanisms (`agents single/self relaunch`, `project agents launch --reuse-home`, `project agents launch --force keep-stale|clean`, and `agents single ... cleanup session`) left over from retired `joined_tmux` workflows, plus an unused `relaunching` registry state. Splitting home lifecycle from process lifecycle into a minimal, non-overlapping verb and state model solves pre-start home materialization and removes the historical overlap at the same time.

## What Changes

- **Add home-only materialization and rebuild verbs (project scope):**
  - Add `houmao-mgr project agents create` to resolve a launch profile or specialist, materialize the full home, memory seed, optional Agent Definition instance state and private workspace, session manifest (`has_started = false`, `native_surface = null`), and non-live gateway `desired-config.json`, and publish a `stopped` (`relaunchable = true`, `stop_reason = "created"`) registry record without starting tmux, a provider process, or a gateway listener.
  - Add `houmao-mgr project agents rebuild --agent-id <id>` to re-apply updated launch-profile or specialist inputs onto an existing `stopped` agent's preserved home while keeping its `agent_id`, provider-local history, memory, and session/gateway continuity (`stop_reason = "rebuilt"`, staying `stopped`).
  - Keep `houmao-mgr project agents launch` strictly as fresh birth (`create` + `start`).
- **BREAKING** **Replace `relaunch`, `launch --reuse-home`, `launch --force`, and `cleanup session` with explicit process-lifecycle verbs (agent scope):**
  - Replace `agents single ... relaunch` with `agents single ... start` (`stopped -> active`, the sole path to start an existing stopped/created/rebuilt agent) and `agents single ... restart` (`active` or degraded/stale -> `active`, including gateway-only recovery and `--chat-session-mode`).
  - Replace `agents self relaunch` with `agents self restart` (current-session active refresh only).
  - Replace `agents single ... cleanup session` (and `--purge-registry`) with `agents single ... remove [--force] [--purge]` while keeping `cleanup logs` and `cleanup mailbox` as maintenance helpers.
  - Remove `--reuse-home` and `--force [keep-stale|clean]` from `houmao-mgr project agents launch`.
- **BREAKING** **Simplify persisted registry states:**
  - Remove the unused `relaunching` value from `LifecycleState`, leaving `active`, `stopped`, and `retired`.
- **Preserve first-launch semantics and execution delegation:**
  - Ensure initial `agents single ... start` of a never-started (`has_started = false`) agent defaults to a fresh provider chat (`new`) rather than prematurely applying a profile's stored restart chat-session policy unless `--chat-session-mode` is passed explicitly.
  - Support `--executor` delegation across `project agents create`, `project agents rebuild`, `agents single ... start`, `restart`, and `remove`, publishing operator locators cleanly even when `native_surface` is `null`.
- Update CLI references, run-phase lifecycle docs, launch-profile docs, packaged system skills, and unit/integration tests for the unified verbs and states.

## Capabilities

### New Capabilities

None. Existing launch, runtime, registry, scope-CLI, cleanup-CLI, execution-context, launch-profile, and CLI-reference capabilities own these behaviors.

### Modified Capabilities

- `houmao-mgr-agents-launch`: define `project agents create`, `project agents rebuild`, and fresh-birth-only `project agents launch` (removing `--reuse-home` and `--force`).
- `houmao-mgr-project-easy-cli`: remove the retired `--reuse-home` and `--force` launch requirements superseded by `create`, `rebuild`, `start`, and `remove`.
- `houmao-mgr-agents-scope-cli`: define `agents single ... start|stop|restart|remove` and `agents self restart`, retiring `relaunch`.
- `houmao-mgr-cleanup-cli`: replace `agents single ... cleanup session` with `agents single ... remove [--force] [--purge]` while retaining `cleanup logs` and `cleanup mailbox`.
- `brain-launch-runtime`: add `prepare_runtime_session()` and `rebuild_stopped_session()`, support prepared `has_started = false` / `native_surface = null` manifests and gateway `desired-config.json` persistence, enforce first-launch chat-session semantics on initial `start`, rename active/stopped revival surfaces to `start` and `restart`, and remove legacy force-takeover and reused-home launch contracts.
- `agent-discovery-registry`: narrow `LifecycleState` to `active`, `stopped`, and `retired` (removing `relaunching`), and define `stopped` (`relaunchable = true`, `stop_reason = "created" | "rebuilt"`) registry publication with `liveness = null`, `gateway = null`, and `native_surface = null`.
- `agent-execution-contexts`: extend `--executor` delegation for `create`, `rebuild`, `start`, `restart`, and `remove`, including operator-locator publication when `native_surface` is `null`.
- `agent-launch-profiles`: align stored restart chat-session policy wording with `start` / `restart` and clarify it does not fire on initial `start` of a freshly `create`d agent.
- `docs-cli-reference`: update CLI and lifecycle references for `create`, `launch`, `rebuild`, `start`, `stop`, `restart`, `remove`, and the three persisted states.

## Impact

- CLI and request models: `src/houmao/project/launch_request.py`, `src/houmao/srv_ctrl/commands/project_easy.py`, `src/houmao/srv_ctrl/commands/agents/core.py`, `src/houmao/srv_ctrl/commands/agents/cleanup.py`, `src/houmao/srv_ctrl/commands/managed_agents.py`, `src/houmao/srv_ctrl/commands/runtime_cleanup.py`, and `src/houmao/srv_ctrl/commands/renderers/agents.py`.
- Runtime, manifest, registry, and backends: `src/houmao/agents/realm_controller/runtime.py`, `src/houmao/agents/realm_controller/manifest.py`, `src/houmao/agents/realm_controller/registry_models.py`, `src/houmao/agents/realm_controller/registry_storage.py`, `src/houmao/agents/realm_controller/gateway_storage.py`, `src/houmao/agents/realm_controller/gateway_service.py`, registry JSON schemas, `src/houmao/passive_server/`, and backend `stopped_revival` constructors under `src/houmao/agents/realm_controller/backends/`.
- Execution delegation: `src/houmao/execution/models.py`, `src/houmao/execution/arguments.py`, `src/houmao/execution/application.py`, `src/houmao/execution/router.py`, and `src/houmao/execution/owner.py`.
- Skills, docs, and tests: packaged skills under `src/houmao/agents/assets/system_skills/`, reference docs under `docs/`, and unit/integration/instructional suites under `tests/`.
