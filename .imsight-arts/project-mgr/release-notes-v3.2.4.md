## Structured App-Server Backend for Codex TUI (`codex_app_server_tui`)

Codex `tui` mode now defaults to the new structured native TUI backend, `codex_app_server_tui`, retiring fragile screen-scraped TUI tracking from ordinary UX. Houmao supervises a detached owner-private `codex app-server --listen unix://` over WebSocket-on-Unix-domain-socket (`ws://localhost/rpc`) inside the agent's private `CODEX_HOME` and launches the real stock Codex TUI in tmux window 0 (`codex resume <thread_id> --remote unix://`) so operators still view and interact with Codex live in tmux. [Codex App-Server Service and TUI](https://igamenovoer.github.io/houmao/reference/run-phase/codex-app-server-service/) · [Backends](https://igamenovoer.github.io/houmao/reference/run-phase/backends/)

Prompt submission, interruption, live turn activity, `codex-native-turn.json` usage accounting, and AG-UI streaming (`native_tui`) run exclusively over JSON-RPC (`evidence_source="tui_native"`, `correlation="native_turn"`), while `terminal_attachment` (`attached`, `detached`, or `unverified`) is reported independently of native server readiness. Persistent owner subscription tracks human-initiated TUI turns (`can_accept_prompt_now=false`), detects steer races without replaying prompts, preserves human-resolvable approvals in `as_is` mode (`approval_pending=true` cleared on `serverRequest/resolved`), pre-seeds private workspace trust and notice suppression for modal-free startup, enforces exact `continue` and `fresh` relaunch, and cleans up both the app-server owner and tmux session on explicit `stop`. Gateway, passive server, and manager CLI reject parser-only `/v1/tui/*`, `send_keys`, and parser timing overrides on `codex_app_server_tui`. [Managed Agent API](https://igamenovoer.github.io/houmao/reference/managed_agent_api/) · [Session Lifecycle](https://igamenovoer.github.io/houmao/reference/run-phase/session-lifecycle/)

## Breaking Changes and Migration

- **Codex `>=0.170.0` required for all live launches.** All packaged Codex launch-policy strategies (`codex_app_server_tui`, `codex_app_server`, `codex_headless`, and env-gated legacy `local_interactive`) and the app-server handshake now enforce `>=0.170.0`. Upgrade installed Codex CLI builds below `0.170.0` before starting new sessions. [Manager CLI](https://igamenovoer.github.io/houmao/reference/cli/houmao-mgr/)
- **Legacy Codex TUI tracking deprecated and removed from ordinary UX.** Screen-scraped Codex `local_interactive` / `codex_tui` tracking is planned for retirement and is no longer offered or accepted by default. To migrate a pre-existing legacy Codex `local_interactive` agent, inspect (`state`) and stop (`stop`) it without setting any environment variable (Houmao emits a retirement warning) and launch a fresh `codex_app_server_tui` agent. Emergency legacy launches or relaunches require `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` (`1`, `true`, `yes`, or `on`) and emit explicit retirement warnings. Historical `0.162.1` recording replay remains intact in `shared_tui_tracking` with deprecation warnings. [TUI Detectors](https://igamenovoer.github.io/houmao/reference/tui-tracking/detectors/)

## Installation

```bash
uv tool install 'houmao==3.2.4'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.2.4
```

[Compare v3.2.3 and v3.2.4](https://github.com/igamenovoer/houmao/compare/v3.2.3...v3.2.4)
