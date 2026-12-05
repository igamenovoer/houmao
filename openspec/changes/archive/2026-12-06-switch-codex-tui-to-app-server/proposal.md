# Proposal

## Why

Codex CLI TUI mode in Houmao currently runs as a screen-scraped `local_interactive` terminal session backed by the `codex_tui` signal detector, which requires ongoing version-by-version visual scraping maintenance and remains fragile against TUI layout drift, paste timing, and scrollback ambiguity. Modern Codex builds (`>=0.170.0`) expose a multi-client `codex app-server` transport (`--listen unix://`) that the stock Codex TUI attaches to natively (`codex resume <thread_id> --remote unix://`), allowing Houmao to control and observe Codex TUI sessions over exact JSON-RPC while operators still see and interact with the real Codex TUI inside tmux.

## What Changes

- Introduce a new structured TUI backend, `codex_app_server_tui`, as the default backend for Codex `tui` mode (`MANAGED_STRUCTURED_TUI_BACKENDS`). It supervises an owner-private `codex app-server --listen unix://` process bound to the agent's `CODEX_HOME`, maintains a persistent JSON-RPC WebSocket-over-UDS subscriber for exact prompt submission, interruption, live activity, approval observation, and usage accounting, and launches the stock Codex TUI in the primary tmux pane (`codex resume <thread_id> --remote unix://`) for live human viewing and keyboard interaction.
- **BREAKING**: Raise the minimum supported Codex version floor for all live Codex launches (`codex_app_server_tui`, `codex_app_server` service, `codex_headless`, and env-forced legacy `local_interactive`) to `>=0.170.0`. Codex builds below `0.170.0` or with unparseable versions fail compatibility validation explicitly before provider start.
- **BREAKING**: Retire legacy parser-backed Codex TUI tracking (`local_interactive` / `codex_tui`) from ordinary UX. Ordinary Codex `tui` launches, project agent defaults, CLI selectors, and parser timing overrides no longer expose or accept legacy Codex TUI tracking. Attempting to start, relaunch, or explicitly request `local_interactive` for Codex without the escape-hatch environment variable fails explicitly with migration guidance.
- Keep the existing `codex_tui` state-tracking implementation (`src/houmao/shared_tui_tracking/apps/codex_tui/`) and Codex `local_interactive` runtime path intact in the codebase for historical recorded-artifact replay and emergency fallback, gated behind `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` (truthy `1`/`true`/`yes`/`on`).
- Emit an explicit deprecation and retirement warning (logged and surfaced to the operator) whenever legacy Codex TUI tracking is invoked via `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1`, via historical `codex_tui` detector resolution, or during read-only inspection and stop of pre-existing legacy Codex `local_interactive` sessions.
- Allow `stop` and read-only `state` inspection on pre-existing persisted legacy Codex `local_interactive` agents without setting `HOUMAO_CODEX_LEGACY_TUI_TRACKING`, emitting the retirement warning so operators can cleanly observe and retire existing agents without getting stranded; block legacy relaunch and new births unless the env var is set.
- Update gateway, passive server, manager CLI, AG-UI transport classification, manifest/registry schemas, launch-policy registry, and reference documentation to treat `codex_app_server_tui` as a native structured TUI alongside `hermes_tui`.

## Capabilities

### New Capabilities

- `codex-app-server-tui`: Owner-private app-server-backed structured Codex TUI runtime (`codex_app_server_tui`), combining persistent multi-client `codex app-server` JSON-RPC control over Unix-socket WebSocket with a live tmux Codex TUI viewport, external human-turn coexistence, terminal attachment tracking, and exact thread continuity.

### Modified Capabilities

- `codex-app-server-control`: Raise the Codex app-server version floor from `0.169.0` to `0.170.0` and extend the protocol adapter to support owner-private multi-client Unix-socket WebSocket transport (`--listen unix://`) and human-TUI coexistence alongside headless `stdio://` service mode.
- `managed-agent-run-modes`: Switch Codex's default `tui` backend from `local_interactive` to `codex_app_server_tui`; gate legacy Codex `local_interactive` births, relaunches, and explicit backend selection behind `HOUMAO_CODEX_LEGACY_TUI_TRACKING` with a retirement warning while keeping read-only inspection and stop available for pre-existing legacy Codex `local_interactive` agents.
- `versioned-launch-policy-registry`: Raise all live Codex launch-policy strategies to `>=0.170.0` and add `codex_app_server_tui` coverage (preserving runtime-home trust and notice suppression for clean TUI startup while applying permissions and developer instructions through native app-server parameters).
- `codex-tui-state-tracking`: Mark the `codex_tui` screen-scraping profile as deprecated and planned for retirement, excluded from ordinary Codex TUI UX and gated to historical replay or env-forced legacy fallback with explicit operator warnings.
- `versioned-tui-signal-profiles`: Update the Codex `codex_tui` registration contract from a silently resolving maintained profile to a deprecated historical-and-fallback profile (retaining the frozen `0.162.x` floor for recorded-artifact replay) that emits an explicit retirement warning on resolution.
- `passive-server-tui-observation`: Treat `codex_app_server_tui` as a structured native TUI (skipping parser-backed `AgentTuiObserver` creation and projecting native observation plus terminal attachment), while emitting retirement warnings when observing pre-existing or env-forced legacy Codex `local_interactive` agents.

## Impact

- Runtime and backends: `src/houmao/agents/realm_controller/run_modes.py`, `models.py`, `boundary_models.py`, `manifest.py`, `registry_models.py`, `launch_plan.py`, `runtime.py`, `owner_admission.py`, `gateway_relaunch.py`, `gateway_service.py`, `usage_support.py`, `usage_adapters/__init__.py`, `backends/codex_app_server.py`, `backends/service_owner.py`, `backends/service_runtime.py`, plus new Codex app-server TUI session and Unix-socket WebSocket transport modules under `src/houmao/agents/realm_controller/backends/`.
- Schemas: `session_manifest.v6.schema.json`, `launch_plan.v3.schema.json`, `managed_agent_registry_record.v5.schema.json`, `live_agent_registry_record.v2.schema.json`, `external_managed_agent_registry_record.v1.schema.json`, and `src/houmao/execution/schemas/executor_agent_locator.v2.schema.json` add `codex_app_server_tui`.
- Launch policy and overrides: `src/houmao/agents/launch_policy/registry/codex.yaml`, `models.py`, `engine.py`, `provider_hooks.py`, `cli.py`, and `src/houmao/agents/launch_overrides/{models,resolver}.py`.
- CLI, passive server, AG-UI, and legacy tracking: `src/houmao/srv_ctrl/commands/{agents/core.py,managed_agents.py,managed_agent_observation.py,project_easy.py}`, `src/houmao/passive_server/{discovery,observation,service}.py`, `src/houmao/ag_ui/runtime.py`, and `src/houmao/shared_tui_tracking/{registry,ownership}.py`.
- Dependencies: Uses the already-declared `websockets>=16,<17` dependency in `pyproject.toml` for WebSocket-over-Unix-domain-socket client framing; no new external dependencies are added.
- Tests and docs: Unit and integration tests covering `codex_app_server_tui` launch/control/relaunch/stop/human-coexistence, the `>=0.170.0` floor, `HOUMAO_CODEX_LEGACY_TUI_TRACKING` opt-in and warnings, pre-existing legacy manifest stop/inspect behavior, preserved `0.162.x` historical replay tests, and updated reference docs under `docs/reference/`.
