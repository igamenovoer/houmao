# Proposal

## Why

Operators often need to materialize complete managed-agent homes from a launch profile or specialist before starting any live provider process, tmux server, or gateway, for example to inspect rendered prompts and workspaces, capture allocated `agent_id` values, or provision external service bindings such as CCCC gateway profiles ahead of startup. Today `houmao-mgr project agents launch` always starts the runtime immediately, while `houmao-mgr internals native-agent brain build` only operates on raw presets and skips launch-profile layers, instance state, memory seeds, and managed-agent registration.

## What Changes

- Add `--no-start` to `houmao-mgr project agents launch` (and `ProjectLaunchRequest`) to run full source resolution, identity allocation, memory seeding, Agent Definition instance state and private workspace setup, prompt composition, `build_brain_home()`, session manifest persistence, and gateway desired-config persistence without starting a tmux server, provider process, or gateway listener.
- Publish the prepared managed agent as a stopped, relaunchable local registry record (`lifecycle.state = "stopped"`, `relaunchable = true`, `stop_reason = "prepared"`, `liveness = null`, `gateway = null`, `native_surface = null`) so it behaves like a stopped managed agent awaiting restart.
- Support starting prepared agents later through either `houmao-mgr agents single --agent-id <id> relaunch` (starting the already-materialized home and persisted gateway configuration as-is) or `houmao-mgr project agents launch --profile <name> --agent-id <id> --reuse-home` (refreshing Houmao-managed home inputs and starting).
- Ensure the first revival of a never-started prepared agent applies first-launch chat-session semantics (`new` unless explicitly overridden) instead of firing a launch profile's stored `relaunch.chat_session` policy prematurely, and ensure every stopped-revival-capable backend accepts a prepared `backend_state` cleanly.
- Extend `--executor` delegation so `project agents launch --no-start --executor <name>` materializes the home and stopped registry record in the owner context and publishes an operator locator without requiring a live native surface.
- Reject `--no-start` combinations that conflict with non-live preparation (`--force` and one-off `--env-set`), keep `--no-start` override-only so it never mutates stored launch profiles, and omit interactive tmux auto-attach on completion.
- Document `--no-start` and the prepare-then-start workflow in the CLI reference and launch-profiles guide.

## Capabilities

### New Capabilities

None. Existing launch, runtime, registry, execution-context, and CLI-reference capabilities own this behavior.

### Modified Capabilities

- `houmao-mgr-agents-launch`: add `--no-start` to `houmao-mgr project agents launch`, define its flag validation rules (`--force`, `--env-set`, `--reuse-home`, `--no-gateway`, `--executor`), override-only profile posture, and non-attaching prepared completion output.
- `brain-launch-runtime`: add non-starting session preparation (`prepare_runtime_session`), prepared manifest and `backend_state` handling with `native_surface = null`, gateway desired-config persistence without spawning a listener, and first-launch chat-session semantics when reviving a prepared never-started session.
- `agent-discovery-registry`: define stopped, relaunchable (`stop_reason = "prepared"`) registry publication without live liveness, gateway, or native-surface coordinates, including cleanup and discovery visibility.
- `agent-execution-contexts`: support delegated `--no-start` preparation through `--executor` and operator-locator publication when no live native surface exists yet.
- `docs-cli-reference`: document `--no-start` on `houmao-mgr project agents launch`, its option rules, and the two start-later commands (`agents single ... relaunch` and `project agents launch ... --reuse-home`).

## Impact

- CLI and request models: `src/houmao/project/launch_request.py`, `src/houmao/srv_ctrl/commands/project_easy.py`, `src/houmao/srv_ctrl/commands/agents/core.py`, and launch completion renderers in `src/houmao/srv_ctrl/commands/renderers/agents.py`.
- Runtime, manifest, gateway, and backends: `src/houmao/agents/realm_controller/runtime.py`, `src/houmao/agents/realm_controller/manifest.py`, `src/houmao/agents/realm_controller/gateway_storage.py`, `src/houmao/execution/tmux_selection.py`, and backend `stopped_revival` constructors under `src/houmao/agents/realm_controller/backends/`.
- Execution delegation: `src/houmao/execution/router.py`, `src/houmao/execution/application.py`, and `src/houmao/execution/arguments.py`.
- Tests and documentation: unit and integration coverage under `tests/unit/` and `tests/integration/`, plus `docs/reference/cli/houmao-mgr.md` and `docs/getting-started/launch-profiles.md`.
