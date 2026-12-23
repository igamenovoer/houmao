# Tasks

## 1. Simplify Persisted Registry States and Prepared Manifest Contract

- [ ] 1.1 Remove `"relaunching"` from `LifecycleState` and related filters/validators across `src/houmao/agents/realm_controller/registry_models.py`, `src/houmao/agents/realm_controller/registry_storage.py`, `src/houmao/server/models.py`, `src/houmao/srv_ctrl/commands/agents/core.py`, `src/houmao/srv_ctrl/commands/managed_agents.py`, `src/houmao/srv_ctrl/commands/runtime_cleanup.py`, and registry JSON schemas (`managed_agent_registry_record.v5.schema.json`, `external_managed_agent_registry_record.v1.schema.json`); verify with unit tests asserting `active`, `stopped`, and `retired` validate while `relaunching` is rejected.
- [ ] 1.2 Add `runtime.has_started: bool = True` and prepared `native_surface = None` support to `src/houmao/agents/realm_controller/manifest.py` (including first prepared-to-live Web manifest transitions while preserving live-to-live immutability guards); verify with manifest unit tests across TUI, headless, structured TUI, service, and Web modes.

## 2. Runtime Preparation, In-Place Rebuild, and Backend Revival

- [ ] 2.1 Extract a shared `GatewayDesiredConfigV1` persistence helper in `src/houmao/agents/realm_controller/gateway_storage.py` and `src/houmao/agents/realm_controller/runtime.py`, and implement `prepare_runtime_session()` over shared non-live setup helpers so `create` writes `session_manifest.json` (`has_started = False`, `native_surface = None`), `gateway_manifest.json`, `desired-config.json`, optional mail-notifier appendix, and a `stopped` (`stop_reason = "created"`) registry record without spawning tmux, a provider, or a gateway (preserving Hermes failure rollback); verify with unit tests asserting persisted gateway config and zero spawned processes.
- [ ] 2.2 Implement `rebuild_stopped_session()` in `src/houmao/agents/realm_controller/runtime.py` to re-project Houmao-managed home files onto a `stopped` agent's preserved home (same runtime root and tool family) while preserving `agent_id`, provider-local history, memory, `session_root`, `queue.sqlite`, and gateway access files, merging explicitly supplied gateway overrides, rejecting `active`/`retired` targets or `gateway_mode` changes, and publishing `stop_reason = "rebuilt"`; verify with unit tests covering profile updates, continuity preservation, and rejection rules.
- [ ] 2.3 Add a centralized prepared `backend_state` builder for all `_STOPPED_SESSION_RELAUNCH_BACKENDS` and update `_create_backend_session(..., stopped_revival=True)` and backend `SessionState.from_payload()` paths (`local_interactive`, `*_headless`, `codex_app_server_tui`, `hermes_tui`, `dsh_web`, `kimi_web`, `service_runtime`) so prepared sessions revive cleanly; verify with unit tests covering every backend family.
- [ ] 2.4 Split runtime entrypoints cleanly around `start` (`revive_stopped_session()` for `stopped -> active`, applying first-launch `new` chat-session semantics when `has_started = False` unless `--chat-session-mode` is passed, flipping `has_started = True` on success, and rolling back on failure) and `restart` (`active`/degraded/stale recovery and gateway-only recovery, updating `gateway_service.py` auto-recovery to call `restart()`); verify with unit tests covering first vs. second `start` chat policy, gateway-only recovery, degraded/stale recovery, and startup failure rollback.

## 3. Project Home CLI (`create`, `launch`, `rebuild`)

- [ ] 3.1 Update `ProjectLaunchRequest` in `src/houmao/project/launch_request.py` to remove `reuse_home` and `force_mode` from fresh launch and add typed create/rebuild request validation (rejecting `--env-set` on `create` and `rebuild`); verify with unit tests covering valid and rejected flag combinations.
- [ ] 3.2 Add `houmao-mgr project agents create` and `houmao-mgr project agents rebuild --agent-id <id>` in `src/houmao/srv_ctrl/commands/project_easy.py`, make `project agents launch` fresh-birth-only (rejecting retired `--reuse-home` and `--force` with clear migration guidance), and update completion rendering in `src/houmao/srv_ctrl/commands/agents/core.py` and `src/houmao/srv_ctrl/commands/renderers/agents.py` to omit interactive tmux auto-attach for `create` and `rebuild`; verify with CLI unit tests covering help output, JSON/plain rendering, and retired-flag guidance.

## 4. Agent Process CLI (`start`, `stop`, `restart`, `remove`)

- [ ] 4.1 Replace `agents single ... relaunch` and `agents self relaunch` in `src/houmao/srv_ctrl/commands/agents/core.py` and `src/houmao/srv_ctrl/commands/managed_agents.py` with `agents single ... start` (`stopped -> active`), `agents single ... restart` (`active`/degraded/stale `-> active`), and `agents self restart` (active current-session refresh only), registering retired-leaf errors for `relaunch`; verify with CLI unit tests covering scope boundaries, state guards (`start` refuses healthy `active`, `restart` refuses `stopped`), and chat-session flags.
- [ ] 4.2 Replace `agents single ... cleanup session` with `agents single ... remove [--dry-run] [--force] [--purge]` in `src/houmao/srv_ctrl/commands/agents/core.py`, `src/houmao/srv_ctrl/commands/agents/cleanup.py`, and `src/houmao/srv_ctrl/commands/runtime_cleanup.py`, keeping `cleanup logs` and `cleanup mailbox` intact and registering a retired-leaf error for `cleanup session`; verify with unit tests covering default retirement, `--purge` deletion, `--force` teardown of healthy/broken active agents, `--dry-run`, and memory preservation.

## 5. Execution Delegation, Packaged Skills, and Documentation

- [ ] 5.1 Extend `ExecutionOperation`, `execution/arguments.py`, `execution/application.py`, `execution/owner.py`, and `execution/router.py` to route `create`, `rebuild`, `start`, `restart`, and `remove` through `--executor` (retiring `"relaunch"` and session `"cleanup"` routing) and publish `ExecutorAgentLocatorV1` on `create` when `native_surface` is `null`; verify with executor delegation unit and integration tests across `web` and `tui` modes.
- [ ] 5.2 Update CLI reference (`docs/reference/cli/houmao-mgr.md`), lifecycle and recovery docs (`docs/getting-started/launch-profiles.md`, `docs/reference/run-phase/session-lifecycle.md`, `docs/reference/run-phase/degraded-stale-recovery.md`), and packaged system skills under `src/houmao/agents/assets/system_skills/` to use `create`/`launch`/`rebuild` and `start`/`stop`/`restart`/`remove` and remove retired `relaunch`, `--reuse-home`, `--force`, `cleanup session`, and `relaunching` guidance; verify documented flags match live `houmao-mgr --help` and check for stale references with `git grep`.

## 6. Cross-Cutting Integration and Quality Checks

- [ ] 6.1 Update existing unit, integration, and instructional tests that invoked `relaunch`, `launch --reuse-home`, `launch --force`, or `cleanup session`, and add end-to-end integration tests under `tests/integration/` (using isolated `tmux -S` sockets with cleared `TMUX` and `TMUX_PANE`) covering `create -> start -> stop -> rebuild -> start -> restart -> remove [--force] [--purge]` plus gateway plugin continuity.
- [ ] 6.2 Run `pixi run format`, `pixi run lint`, `pixi run typecheck`, `pixi run test`, and the updated integration suites, confirming all checks pass cleanly.

## Workflow Follow-Up

- Archive `simplify-managed-agent-lifecycle` after implementation and verification complete.
