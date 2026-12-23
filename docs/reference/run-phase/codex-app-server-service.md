# Codex App-Server Service and Structured TUI

Codex app-server control requires Codex CLI `0.170.0` or later and powers two managed backends: headless service mode (`codex_app_server`, `--mode service`) and structured TUI mode (`codex_app_server_tui`, the default for `--mode tui`). In both modes, Houmao verifies the native handshake, peer version (`>=0.170.0`), and private `CODEX_HOME` before binding one conversation thread and publishing readiness. The provider and model come from the managed home and launch configuration. [Run Modes and Backends](backends.md)

```bash
houmao-mgr project agents launch --profile codex-lab --mode service
houmao-mgr project agents launch --profile codex-lab --mode tui
houmao-mgr agents single --agent-id "$agent_id" control prompt --text 'Inspect the current workspace.'
houmao-mgr agents single --agent-id "$agent_id" state
```

## Transport and Surface Separation

In `--mode service` (`codex_app_server`), Houmao starts a private `codex app-server --listen stdio://` child in the selected workspace and `CODEX_HOME` and exposes no terminal or browser handoff.

In `--mode tui` (`codex_app_server_tui`), Houmao starts a detached `ServiceOwner` outside tmux that spawns an owner-private `codex app-server --listen unix://` process bound to `<CODEX_HOME>/app-server-control/app-server-control.sock`. The owner rejects pre-existing foreign listeners, verifies child PID and peer credentials, connects over the Unix-socket WebSocket endpoint (`ws://localhost/rpc` without an `Origin` header), creates or resumes the bound thread, and subscribes before Houmao launches the stock Codex TUI (`codex resume <thread_id> --remote unix://`) inside tmux window `0` with `remain-on-exit on`. Prompt submission, interruption, live activity, and usage attribution travel over the owner RPC connection (`source="tui_native"`), while `terminal_attachment` (`attached`, `detached`, or `unverified`) tracks the tmux pane independently of `connection_ready`. Closing the tmux TUI pane leaves the owned app-server and pinned thread alive; parser-only controls such as `send_keys` are rejected as unsupported.

## Startup Permissions and Interactive Approvals

App-server startup uses the same `tool_params.approval_policy` and `tool_params.sandbox_mode` settings as Codex CLI modes. For example, this profile requests a read-only sandbox with the unattended default approval policy (`never`).

```yaml
tool_params:
  sandbox_mode: read-only
```

With `as_is`, omitted fields follow the native baseline. Houmao sends the resolved settings to `thread/start` or `thread/resume` and verifies the effective native policy before declaring the owner ready. [Codex permission settings](backends.md#codex_headless).

In headless `codex_app_server` mode, the owner declines server-initiated requests that require a human answer. In `codex_app_server_tui` `unattended` mode, Houmao binds `approvalPolicy="never"` and `sandbox="danger-full-access"` and replies cleanly to any unexpected residual server request so unattended execution does not stall. In `codex_app_server_tui` `as_is` mode, Houmao leaves supported interactive approval and user-input requests (`item/commandExecution/requestApproval`, `item/fileChange/requestApproval`, `item/permissions/requestApproval`, and `item/tool/requestUserInput`) pending for the operator in tmux, publishes `approval_pending=true` and `activity_phase="awaiting_permission"`, and clears each pending entry when `serverRequest/resolved` arrives.

## Request State and Human Coexistence

The manager, signed gateway, and AG-UI share the same owner reservation (`mode="service"` for `codex_app_server` and `mode="tui"` for `codex_app_server_tui`). Codex's `turn/start` acknowledgment identifies the accepted native turn. While a managed turn runs, Houmao projects correlated item-start, item-completion, reasoning, and assistant-delta notifications into live `ServiceTurnActivityV1` observations without exposing raw tool inputs or outputs. The owner matches `turn/completed` against that thread and turn before reporting a final outcome. Turns default to unbounded execution budgets while the app-server connection stays healthy; if a caller configures `turn_timeout_seconds` or `inactivity_timeout_seconds` and it expires, the adapter sends `turn/interrupt` for the verified thread and turn first and settles cleanly as `interrupted` before degrading to `uncertain`. It preserves partial assistant output when the turn fails or is interrupted. If the connection disappears before that outcome, inspect the retained evidence through the exact managed request record (`service-request.json`).

In `codex_app_server_tui`, the owner maintains a persistent subscription to the bound thread and tracks external human turns started directly inside the tmux TUI (`thread/status/changed`, foreign `turn/started`, and foreign `turn/completed`). While a human turn is active, observation reports `can_accept_prompt_now=false` with the active foreign turn ID, ordinary managed prompts refuse before writing `turn/start`, and foreign notifications never settle or corrupt managed requests. If a human turn begins after the idle check and wins a steer race on the server, the adapter detects the foreign turn ID without replaying the prompt.

Use the launch profile to select the model and reasoning settings. Per-request execution overrides are not exposed on app-server turns.

Qualified managed usage comes from the native rollout's response records for the exact turn (`codex-native-turn.json`). The authenticated gateway and passive server return those records by managed request ID. The collector waits for the corresponding rollout boundary before finalizing usage. [Usage Records](usage-records.md)

## CCCC Model-Input Evidence

To observe when an addressed CCCC message reaches the model through a command result, set `CODEX_ROLLOUT_TRACE_ROOT` in the launch environment to an existing owner-private directory. Codex writes native traces to that directory, including prompt and tool content. The gateway checks successful provider requests for the current service incarnation and shares only matching evidence IDs with the plugin. Supported compressed trace bundles require the local `zstd` executable. Missing, incomplete, oversized, or unsupported native evidence leaves the presentation milestone unknown.

## Exact Resume and Teardown

A failed gateway limits the managed agent to saved observations until `agents single ... restart`. `interrupt` targets the current managed turn on the recorded thread. Explicit `stop` terminates the owned app-server process and its adopted descendants, and in `codex_app_server_tui` mode removes the managed tmux session while retaining the saved thread metadata. Exact continuation via `start` (from `stopped`) or `restart` (from `active`) establishes a new owner incarnation (and a fresh tmux Codex TUI pane in `codex_app_server_tui` mode) after verifying the saved native thread, private home, rollout, and workspace; if verification fails, the command fails without creating a replacement thread.

```bash
houmao-mgr agents single --agent-id "$agent_id" stop
houmao-mgr agents single --agent-id "$agent_id" start \
  --chat-session-mode exact --chat-session-id "$native_thread_id"
```

Retired app-server manifests require a fresh managed launch. The current owner proves its identity through its saved incarnation, generation, native thread, and private channel. [Gateway Access and Enrollment](../gateway/operations/access.md).
