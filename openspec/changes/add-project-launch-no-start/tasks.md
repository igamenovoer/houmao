# Tasks

## 1. Request Model, CLI Flag, and Pre-Mutation Validation

- [ ] 1.1 Add `no_start: bool = False` (with optional-null normalization) to `ProjectLaunchRequest` in `src/houmao/project/launch_request.py` and reject `no_start` combined with `force_mode` or non-empty `env_set` inside `validate_combinations()`; verify with unit tests in `tests/unit/` covering valid combinations (`--reuse-home`, `--no-gateway`, gateway options, `--executor`) and rejected combinations (`--force`, `--force clean`, `--env-set`).
- [ ] 1.2 Add `--no-start` to `houmao-mgr project agents launch` in `src/houmao/srv_ctrl/commands/project_easy.py`, plumb `no_start` into `launch_project_agent()` and `launch_managed_agent_locally()` in `src/houmao/srv_ctrl/commands/agents/core.py`, and ensure stored launch profiles are never mutated and active live owners for the same `agent_id` fail before mutation; verify with CLI unit tests checking `--help` output and refusal against an active owner.

## 2. Prepared Session Manifest, Gateway Desired Config, and Registry Publication

- [ ] 2.1 Add `runtime.has_started: bool = True` support and prepared `native_surface = None` handling to `src/houmao/agents/realm_controller/manifest.py` (including Web prepared-to-live first-transition support in `write_session_manifest()`), and add unit tests verifying prepared manifests validate across TUI, headless, structured TUI, service, and Web modes while preserving live-to-live immutability guards.
- [ ] 2.2 Extract a shared gateway desired-config persistence helper used by both `_start_gateway()` and non-starting preparation in `src/houmao/agents/realm_controller/runtime.py` and `src/houmao/agents/realm_controller/gateway_storage.py` so `prepare_runtime_session()` writes `gateway_manifest.json`, `desired-config.json` (host, port, execution mode, plugins, access config, TUI timings), and any launch-profile mail-notifier appendix without spawning a listener or writing `relaunch-continuity.json`; verify with unit tests asserting persisted config fidelity and absence of live runtime files.
- [ ] 2.3 Implement `prepare_runtime_session()` over shared non-live setup helpers in `src/houmao/agents/realm_controller/runtime.py`, wire `launch_managed_agent_locally(no_start=True)` to call it instead of `start_runtime_session()`, publish the stopped relaunchable registry record (`state = "stopped"`, `relaunchable = true`, `stop_reason = "prepared"`, `liveness = null`, `gateway = null`, `native_surface = null`, planned `terminal` socket/name), and preserve Hermes failure rollback on partial failure; verify with unit tests covering no tmux/provider/gateway spawn, `--state stopped|all` vs. default active listing, `agents single ... home|state|cleanup session`, and Hermes rollback.

## 3. Prepared-Session Revival Across Backends and First-Start Semantics

- [ ] 3.1 Add a centralized prepared `backend_state` builder for every backend in `_STOPPED_SESSION_RELAUNCH_BACKENDS` and update `_create_backend_session(..., stopped_revival=True)` and backend `SessionState.from_payload()` paths (`local_interactive`, `*_headless`, `codex_app_server_tui`, `hermes_tui`, `dsh_web`, `kimi_web`, `service_runtime`) to accept prepared never-started state cleanly; verify with unit tests covering prepared-state construction and stopped-revival loading for all backend families.
- [ ] 3.2 Update `RuntimeSessionController.revive_stopped_session()` in `src/houmao/agents/realm_controller/runtime.py` so an initial revival of a `has_started = False` session skips live-body recovery, uses fresh first-launch chat-session mode (`new`) instead of the profile's stored `relaunch.chat_session` policy unless `--chat-session-mode` is explicitly supplied, flips `has_started = True` on success, attaches the gateway from `desired-config.json`, and rolls back cleanly on startup failure; verify with unit tests covering first-vs-second relaunch chat policy, explicit `--chat-session-mode` override, gateway attachment, and startup failure rollback.

## 4. Executor Delegation, Completion Output, and Documentation

- [ ] 4.1 Update `build_local_launch_completion()`, `render_local_launch_completion()`, and renderers in `src/houmao/srv_ctrl/commands/agents/core.py` and `src/houmao/srv_ctrl/commands/renderers/agents.py` to emit prepared completion metadata (`lifecycle_state = "stopped"`, `stop_reason = "prepared"`, `native_surface = null`, start-later hints) without interactive tmux auto-attach; verify with unit tests in interactive and JSON output modes.
- [ ] 4.2 Update `launch_with_executor()` in `src/houmao/execution/router.py` so delegated `--no-start` requests publish `ExecutorAgentLocatorV1` cleanly when `native_surface` is `None` (including `web` and `tui` modes) and subsequent delegated `agents single --agent-id <id> state|home|relaunch|cleanup session` target the prepared owner record; verify with executor delegation tests.
- [ ] 4.3 Document `--no-start` on `houmao-mgr project agents launch`, its flag exclusions (`--force`, `--env-set`), override-only posture, and both start-later paths (`agents single --agent-id <id> relaunch` and `project agents launch ... --reuse-home`) in `docs/reference/cli/houmao-mgr.md` and `docs/getting-started/launch-profiles.md`; verify documented flags match live `houmao-mgr project agents launch --help`.

## 5. Cross-Cutting Integration and Quality Checks

- [ ] 5.1 Add end-to-end integration tests under `tests/integration/` using isolated `tmux -S` sockets (clearing `TMUX` and `TMUX_PANE`) exercising `project agents launch --profile ... --no-start` followed by both (a) `agents single --agent-id <id> relaunch` (verifying persisted gateway plugins/config attach and live turn readiness) and (b) `project agents launch --profile ... --agent-id <id> --reuse-home` (both with and without `--no-start`), plus prepared-session cleanup.
- [ ] 5.2 Run `pixi run format`, `pixi run lint`, `pixi run typecheck`, `pixi run test`, and the new integration tests, and confirm all checks pass without regressions.

## Workflow Follow-Up

- Archive `add-project-launch-no-start` after implementation and verification complete.
