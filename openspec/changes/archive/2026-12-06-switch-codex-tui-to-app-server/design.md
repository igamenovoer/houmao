# Design

## Context

See [proposal.md](./proposal.md) for motivation and capability scope.

Currently in Houmao, `codex` supports three run modes in `src/houmao/agents/realm_controller/run_modes.py`: `headless` (`codex_headless`), `service` (`codex_app_server`, running `codex app-server --listen stdio://` behind `ServiceOwner`), and `tui` (`local_interactive`, running standalone `codex` inside tmux with screen-scraped state tracking via `shared_tui_tracking/apps/codex_tui/`). Houmao already models structured native TUI backends through `MANAGED_STRUCTURED_TUI_BACKENDS` (currently `{"hermes_tui"}`), where `mode="tui"` exposes a live tmux `TerminalNativeSurfaceV1` alongside `evidence_source="tui_native"`, `correlation="native_turn"`, and structured RPC control without `send_keys` or terminal parser observation.

In upstream Codex (`>=0.170.0`, verified locally against `codex-cli 0.173.0` and `extern/orphan/codex`), `codex app-server --listen unix://` binds a private Unix-domain-socket WebSocket listener at `<CODEX_HOME>/app-server-control/app-server-control.sock` (using a short protected physical socket path with a symlink to avoid Linux `sun_path` length limits and `0o700`/`0o600` permissions). Every loaded thread fans out notifications (`turn/started`, `item/*`, `turn/completed`, `thread/status/changed`) and server requests (`ServerRequest` / `serverRequest/resolved`) to all subscribed connections. When a stock Codex TUI attaches with `codex resume <thread_id> --remote unix://` in the same `CODEX_HOME`, Codex classifies the connection as `AppServerTarget::LocalDaemon { allow_embedded_fallback: false }` (keeping local workspace features while failing closed) and preserves rejoin semantics whenever Houmao's persistent owner connection is already subscribed (`has_subscribers == true`).

## Goals / Non-Goals

**Goals:**

- Make `codex_app_server_tui` the default backend for Codex `tui` mode, providing exact JSON-RPC control, live streaming activity, usage attribution, and live human tmux TUI interaction without screen scraping.
- Reuse the existing `ServiceOwner` and `CodexAppServerProvider` protocol machinery by abstracting the transport (`stdio://` vs. `unix://` WebSocket) rather than duplicating Codex protocol handling.
- Enforce `>=0.170.0` across all live Codex launch strategies while preserving frozen `0.162.x` `codex_tui` replay fixtures and tests.
- Hide legacy Codex TUI tracking from ordinary UX, require `HOUMAO_CODEX_LEGACY_TUI_TRACKING` to opt in for new births or relaunches, emit a clear retirement warning whenever legacy tracking runs, and allow clean read-only inspection and `stop` on pre-existing legacy Codex `local_interactive` agents.

**Non-Goals:**

- Removing `src/houmao/shared_tui_tracking/apps/codex_tui/` or Codex `local_interactive` code paths in this change (they stay retained for historical replay and emergency fallback until a future removal release).
- Adding new third-party Python dependencies (`websockets>=16,<17` is already declared in `pyproject.toml`).
- Detecting unsent human composer drafts or purely local TUI overlays (`/model`, `/help`) over `app-server` RPC; RPC prompt injection does not corrupt local composer keystrokes.
- Changing Claude Code or Kimi Code TUI tracking behavior.

## Decisions

### 1. Distinct Structured TUI Backend Identifier (`codex_app_server_tui`)

Add `"codex_app_server_tui"` to `BackendKind` and `MANAGED_STRUCTURED_TUI_BACKENDS` (`frozenset({"hermes_tui", "codex_app_server_tui"})`), mapping `_TOOL_MODE_BACKENDS["codex"]["tui"] = "codex_app_server_tui"`.

- **Rationale:** `run_modes.py` maintains a 1-to-1 `_MODE_BY_BACKEND` table (`codex_app_server` already maps to `mode="service"`). Using `codex_app_server_tui` keeps `service` and `tui` cleanly separated across manifests, schemas, gateway adapters, passive server, and AG-UI, and avoids naming collision with `shared_tui_tracking`'s legacy `app_id="codex_tui"`.
- **Alternatives considered:** Reusing `"codex_app_server"` with a manifest flag (rejected because it breaks `_MODE_BY_BACKEND` and capability projection invariants); naming the backend `"codex_tui"` (rejected because it collides conceptually with the deprecated `codex_tui` tracker profile in logs, specs, and tests).

### 2. Multi-Client Transport: Private `codex app-server --listen unix://` with WebSocket-over-UDS

Run the owned Codex backend with `codex app-server --listen unix://` under the agent's private `CODEX_HOME`, and connect Houmao's provider client using `websockets.sync.client.unix_connect(<socket_path>, uri="ws://localhost/rpc")` (no `Origin` header, text frames carrying JSON-RPC v2 messages).

```mermaid
flowchart LR
    Mgr["houmao-mgr / Gateway / Passive Server / AG-UI"]
    Owner["Detached ServiceOwner (owner.sock + descriptor.json)"]
    Server["codex app-server --listen unix:// (private CODEX_HOME)"]
    Tui["Stock Codex TUI in tmux window 0 (codex resume <thread_id> --remote unix://)"]

    Mgr -->|"private owner.sock RPC"| Owner
    Owner -->|"WebSocket over UDS (ws://localhost/rpc)"| Server
    Tui -->|"WebSocket over UDS (--remote unix://)"| Server
    Owner -.->|"supervises child + reaps on stop"| Server
```

- **Rationale:**
  - `unix://` creates a user-private socket (`0o700` dir, `0o600` socket) with a short physical path and symlink at `<CODEX_HOME>/app-server-control/app-server-control.sock`, preventing `sun_path` overflow under deep Houmao runtime roots and eliminating TCP port allocation and bearer-token management.
  - Because `<CODEX_HOME>` is private to the managed agent (guarded by `.houmao-codex-service.lock`), passing `--remote unix://` to the TUI inside that same `CODEX_HOME` resolves to `AppServerTarget::LocalDaemon { allow_embedded_fallback: false }` in Codex, preserving local workspace UX while guaranteeing the TUI fails closed rather than spawning an independent embedded server.
- **Alternatives considered:** Loopback TCP `ws://127.0.0.1:<port>` with `--ws-auth capability-token` (rejected as default because it requires port probing/allocation, token lifecycle files passed via `--remote-auth-token-env`, and puts Codex TUI into `uses_remote_workspace() == true` mode which degrades local workspace operations).

### 3. Transport Abstraction Shared Between `codex_app_server` and `codex_app_server_tui`

Extract a minimal bidirectional JSON-RPC transport protocol in `src/houmao/agents/realm_controller/backends/` implemented by both `DshAcpConnection` (stdio, used by `codex_app_server` service mode) and a new `CodexUnixWebSocketConnection` (spawning `codex app-server --listen unix://`, waiting for socket readiness with bounded timeout, verifying child PID/birth token, connecting via `websockets.sync.client.unix_connect`, and running a dedicated reader thread with `before_write` fencing and clean shutdown).

- **Rationale:** `CodexAppServerProvider` already implements version/home handshake verification, exact thread start/resume with rollout validation, `turn/start` with `clientUserMessageId`, `turn/interrupt`, `ServiceActivityTracker`, cancel-first timeouts, and `codex-native-turn.json` usage persistence. Parameterizing its transport avoids duplicating protocol logic and keeps `codex_app_server` (service mode) and `codex_app_server_tui` (TUI mode) aligned on one wire implementation.
- **Alternatives considered:** Building a separate client module modeled on `HermesClient` that opens a new short-lived connection per call (rejected because Codex `app-server` only preserves rejoin semantics and fans out live turn/approval events to persistently subscribed connections; opening fresh connections per poll would lose real-time thread status, external turn tracking, and `has_subscribers` protection).

### 4. Process Ownership, Tmux Layout, and `terminal_attachment`

Introduce `CodexAppServerTuiSession` and `CodexAppServerTuiSessionState` (persisted in `backend_state`, mirroring `HermesTuiSession` + `ManagedServiceSessionState`):

- **Detached `ServiceOwner`:** Started as a detached process (`start_new_session=True`, not inside tmux window 0) owning `codex app-server --listen unix://` and recording `descriptor.json` (`owner_pid`, `owner_birth_token`, `native_pid`, `native_birth_token`, `socket_path`, `native_session_id`, `service_incarnation`). `ServiceOwner._check_input` accepts `authority.mode == "tui"` when `authority.backend == "codex_app_server_tui"` (matching `"service"` for `MANAGED_SERVICE_BACKENDS`), and uses `OwnerPromptClaim(..., mode="tui")`.
- **Tmux primary pane (`TerminalNativeSurfaceV1`):** After `ServiceOwner` reports ready with a verified `thread_id`, `CodexAppServerTuiSession` creates the tmux session with window 0 dedicated to the real Codex TUI (`codex resume <thread_id> --remote unix://` with `CODEX_HOME=<private_home>`, `remain-on-exit on`, private environment wrapper). If TUI startup fails, initial launch rolls back both tmux and `ServiceOwner`.
- **Independent attachment tracking:** `terminal_attachment()` inspects the recorded tmux session, window, pane, PID, and process birth token to report `attached`, `detached`, or `unverified` independently of `ServiceOwner`'s native `connection_ready`.
- **Stop & relaunch:** Explicit `stop` stops `ServiceOwner` (which closes the WebSocket, terminates `codex app-server` and adopted descendants, and cleans up the owner socket) and kills the managed tmux session. Explicit `relaunch` starts a new `ServiceOwner` incarnation (exact `thread/resume` for `continue`, new `thread/start` for `fresh`) and attaches a fresh tmux Codex TUI pane.

### 5. Human-TUI Coexistence, Foreign Turn Fencing, and Approval Handling

Extend `CodexAppServerProvider` when configured for multi-client TUI mode (`multi_client=True`):

- **External turn tracking:** On `_receive`, track `thread/status/changed` and any `turn/started` / `turn/completed` whose `turn_id` does not belong to `self.m_active`. While an external turn is active (or `m_thread_status != "idle"`), `observe()` reports `can_accept_prompt_now=False`, `active_turn_id=<foreign_turn_id>`, and ordinary prompts fail before writing `turn/start`. Foreign notifications never enter `active.notifications` or settle managed requests.
- **Steer-race detection:** Immediately before writing `turn/start`, `_verify_idle()` and `_authorize()` check idle state under lock. If a human turn raced between check and server execution and Codex returns a `turn.id` matching a known external/retired turn (steer fallback), treat it as a raced foreign handoff rather than binding a fresh managed turn to the human's turn, preserving uncertainty/conflict diagnostics without replaying the prompt.
- **Mode-aware `ServerRequest` handling:**
  - `codex_app_server` (headless service): keep existing bounded decline for interactive approval/user-input methods.
  - `codex_app_server_tui` with `operator_prompt_mode == "unattended"`: thread is bound with `approvalPolicy="never"` and `sandbox="danger-full-access"`; any unexpected residual request receives a bounded response so unattended work cannot hang.
  - `codex_app_server_tui` with `operator_prompt_mode == "as_is"`: do NOT reply to supported interactive approval/user-input `ServerRequest`s (`item/commandExecution/requestApproval`, `item/fileChange/requestApproval`, `item/permissions/requestApproval`, `item/tool/requestUserInput`); instead record their `request_id` in `m_pending_approvals`, expose `approval_pending=True` and `activity_phase="awaiting_permission"`, and clear each entry when `serverRequest/resolved` arrives after the human acts in tmux.

### 6. Gateway, Passive Server, AG-UI, and Manager Integration

Generalize structured-TUI branching across the codebase from hardcoded `backend == "hermes_tui"` checks to `backend in MANAGED_STRUCTURED_TUI_BACKENDS` (with backend-specific adapter dispatch only where `HermesTuiSession` and `CodexAppServerTuiSession` differ):

- `gateway_service.py`: Add `_CodexAppServerTuiGatewayAdapter` (combining `ManagedServiceSession`/`ServiceOwner` RPC execution + `CodexAppServerTuiSession.terminal_attachment()`), emit structured `ManagedControlObservationV1(source="tui_native", ...)`, reject parser-only routes (`/v1/tui/*` -> HTTP 501) and timing overrides with backend-neutral structured-TUI messages.
- `gateway_relaunch.py`, `owner_admission.py`, `manifest.py`, `boundary_models.py`, `registry_models.py`, `schemas/*.json`: Admit `codex_app_server_tui` as a tmux-backed `TerminalNativeSurfaceV1` structured-TUI backend with service-owner metadata and `codex-native-turn.json` usage accounting (`usage_support.py`).
- `passive_server/{discovery,observation,service}.py` & `srv_ctrl/commands/managed_agent_observation.py`: Already keyed on `MANAGED_STRUCTURED_TUI_BACKENDS`; wire `codex_app_server_tui` observation projection to read `CodexAppServerTuiSession.observe_managed_tui()` and omit `AgentTuiObserver`.
- `ag_ui/runtime.py`: Map `codex_app_server_tui` to `"native_tui"` (matching `hermes_tui`).

### 7. Version Floor (`>=0.170.0`), Env Override (`HOUMAO_CODEX_LEGACY_TUI_TRACKING`), and Retirement Warnings

- **Central helper (`run_modes.py`):** Define `CODEX_LEGACY_TUI_TRACKING_ENV_VAR = "HOUMAO_CODEX_LEGACY_TUI_TRACKING"` and `is_codex_legacy_tui_tracking_enabled(env=None) -> bool` (truthy `1`, `true`, `yes`, `on`, case-insensitive) plus one canonical retirement warning message constant and helper.
- **Launch-policy floor (`launch_policy/registry/codex.yaml`):**
  - Update both Codex strategies to `supported_versions: ">=0.170.0"` (`codex-unattended-0.170-plus` for `raw_launch`, `codex_headless`, `cao_rest`; `codex-app-server-unattended-0.170-plus` for `codex_app_server` and `codex_app_server_tui`).
  - For `codex_app_server_tui`, apply runtime-home workspace trust (`codex.ensure_project_trust`), model migration state, and notice/tooltip suppression in `CODEX_HOME/config.toml` so the attached tmux TUI launches straight into the resumed thread with no trust/warning modal, while NOT appending legacy TUI `--config` flags to the `app-server` process (passing `approvalPolicy`, `sandbox`, and `developerInstructions` via thread RPC parameters).
  - Add `"0.170.0"` / `"0.173.0"` qualification entries where version sets are checked (`usage_adapters/__init__.py`, keeping `>=0.170.0` verification in `codex_app_server.py`).
- **Ordinary UX vs. forced legacy fallback:**
  - `resolve_run_mode("codex", mode="tui")` selects `codex_app_server_tui` when env is unset, or `local_interactive` (emitting the retirement warning) when `HOUMAO_CODEX_LEGACY_TUI_TRACKING` is enabled.
  - Explicit `backend="local_interactive"` for Codex is rejected in `resolve_run_mode` / launch preflight when `HOUMAO_CODEX_LEGACY_TUI_TRACKING` is unset.
  - `validate_mode_binding("codex", "tui", "local_interactive")` stays valid for persisted manifest decoding so read-only `state` inspection and `stop` continue working on pre-existing legacy Codex agents (emitting the retirement warning), while `relaunch` explicitly checks `is_codex_legacy_tui_tracking_enabled()` and rejects when unset.
  - `shared_tui_tracking/registry.py`: Add `deprecated: bool = False` and `deprecation_warning: str | None = None` to `DetectorProfileRegistration` / `ResolvedDetectorProfile`, mark `codex_tui` (`minimum_supported_version=(0, 162, 1)`, `qualified_through_version="0.162.1"`) as deprecated, and emit `warnings.warn(..., DeprecationWarning)` + structured logger warning on resolution. Existing `0.162.1` historical qualification fixtures continue passing.

## Risks / Trade-offs

- **Risk: Codex TUI `thread/resume` clobbers Houmao's `developerInstructions` or permissions** → Mitigation: Houmao's `ServiceOwner` connects and binds the thread *before* launching the tmux TUI and keeps its WebSocket connection subscribed (`has_subscribers == true`), which triggers Codex's rejoin preservation path (`thread_processor.rs:4612-4659`). Add an integration test verifying that TUI attachment preserves thread `developerInstructions`, `approvalPolicy`, `sandbox`, and `model`.
- **Risk: `codex resume <thread_id> --remote unix://` hits workspace trust or onboarding modals** → Mitigation: Pre-seed `projects.<resolved_workdir>.trust_level = "trusted"` and `notice.hide_full_access_warning = true` in the agent's private `CODEX_HOME/config.toml` during launch policy application before starting the TUI, and test fresh untrusted git workdirs.
- **Risk: Orphaned `codex app-server` or tmux pane on partial startup failure or stop** → Mitigation: Wrap startup in rollback cleanup (stop `ServiceOwner` if tmux creation/TUI start fails, kill tmux if manifest publication fails) and enforce dual teardown (service owner + adopted descendants + tmux session) on explicit `stop`.
- **Risk: Human-initiated turn races Houmao `turn/start` after the idle check** → Mitigation: Keep `ServiceOwner` persistently subscribed to thread notifications, check both live status and `thread/read` under the write lock, and verify the returned `turn.id` is not an active foreign or retired turn before binding it to the managed request.
- **Risk: `ServiceOwner` in detached mode lacks tmux log visibility when debugging startup failures** → Mitigation: Keep `provider-stderr.log`, `startup-owner.json`, and `startup-failure.json` under the agent's private service root (`ServiceOwnerConfig.root`), matching existing `codex_app_server` diagnostics.
- **Risk: Existing tests or scripts assume Codex `tui` defaults to `local_interactive` or Codex `0.162.1` launches** → Mitigation: Audit and update unit/integration tests that launch Codex in `tui` mode or pin Codex `0.162.1` / `0.169.0` versions, while preserving frozen `0.162.1` `shared_tui_tracking` replay tests.

## Migration Plan

1. Upgrade installed Codex CLI on target hosts to `>=0.170.0` (local development host is already on `0.173.0`).
2. Existing pre-change Codex `local_interactive` agents can still be inspected (`state`) and stopped (`stop`) without setting any environment variable (operators see a retirement warning); to move them to the new backend, stop the legacy agent and launch a fresh Codex TUI agent (`codex_app_server_tui`).
3. If an operator temporarily needs the historical screen-scraped Codex TUI path for an edge case or debugging, set `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` (explicit retirement warnings are emitted on launch, relaunch, and observation).
4. Once `codex_app_server_tui` is proven across live deployments, a follow-up change can remove the `HOUMAO_CODEX_LEGACY_TUI_TRACKING` escape hatch and `shared_tui_tracking/apps/codex_tui/`.
