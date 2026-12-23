# Backends

All agent sessions in Houmao are executed by a backend. Each backend implements the `InteractiveSession` protocol, providing a uniform interface for prompt delivery, interruption, and termination regardless of the underlying agent tool or execution mode.

The canonical backend list is defined by the `BackendKind` literal type in `src/houmao/agents/realm_controller/models.py`. Adding a new backend requires updating `BackendKind`, wiring the backend through `launch_plan.py`, and implementing the `InteractiveSession` protocol.

## BackendKind

```python
BackendKind = Literal[
    "local_interactive",
    "claude_headless",
    "codex_headless",
    "kimi_headless",
    "kimi_acp",
    "kimi_web",
    "dsh_headless",
    "dsh_web",
    "dsh_acp",
    "hermes_headless",
    "hermes_service",
    "hermes_tui",
    "codex_app_server",
    "codex_app_server_tui",
    "cao_rest",
    "houmao_server_rest",
]
```

## Backend Dispatch

```mermaid
flowchart LR
    LP["LaunchPlan<br/>.backend"]

    LI["LocalInteractiveSession<br/>persistent TUI in tmux pane<br/>send_prompt via tmux paste<br/>captures pane output"]
    CH["ClaudeHeadlessSession<br/>claude -p per turn<br/>JSON streaming output<br/>--continue for resume"]
    CX["CodexHeadlessSession<br/>codex exec --json per turn<br/>resume via thread_id"]
    KH["KimiHeadlessSession<br/>kimi -p per turn<br/>--session <session_id>"]
    KA["Kimi ACP service<br/>kimi acp over stdio<br/>exact native session binding"]
    KW["Kimi Web host<br/>browser and native API<br/>exact native session binding"]
    DS["DSH headless profile<br/>one CLI worker per turn<br/>exact native session resume"]
    DA["DSH ACP service<br/>one persistent child<br/>exact native session binding"]
    DW["DSH Web host<br/>verified browser origin and session"]
    LEG["Legacy/internal backends<br/>cao_rest / houmao_server_rest<br/>rejected for new public launches"]
    CS["Codex app-server<br/>owned stdio service<br/>exact native thread binding"]
    CT["CodexAppServerTuiSession<br/>owned unix:// app-server + tmux TUI<br/>native RPC control and live view"]

    LP -->|local_interactive| LI
    LP -->|claude_headless| CH
    LP -->|codex_headless| CX
    LP -->|kimi_headless| KH
    LP -->|kimi_acp| KA
    LP -->|kimi_web| KW
    LP -->|dsh_headless| DS
    LP -->|dsh_acp| DA
    LP -->|dsh_web| DW
    LP -.->|legacy manifests only| LEG
    LP -->|codex_app_server| CS
    LP -->|codex_app_server_tui| CT
```

## Backend Reference

### local_interactive (primary for Claude and Kimi; deprecated fallback for Codex)

**Source:** `backends/local_interactive.py`

The primary interactive backend for Claude Code and Kimi Code. The agent runs as a real interactive CLI process inside a tmux pane, preserving the tool's native user experience (colors, interactive prompts, streaming output). Codex `tui` defaults to `codex_app_server_tui`; legacy Codex `local_interactive` tracking is deprecated and planned for retirement, requiring `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` for new launches, `start`, or `restart` while continuing to allow read-only inspection and `stop` on pre-existing instances with a retirement warning.

- **Session class:** `LocalInteractiveSession`
- **Prompt delivery:** via tmux paste-buffer with bracketed paste and a separate final submit key.
- **`start` and `restart` continuation:** provider-native startup arguments are applied before spawning the TUI in tmux window `0`.
- **Interrupt:** Escape is the primary interrupt/cancel key for maintained TUI providers, including Kimi Code.
- **Role injection:** tool-dependent; see [Role Injection](role-injection.md).
- **Use case:** development, debugging, and any workflow where direct interactive access to the agent is valuable.

Claude and Codex use the same startup permission fields in TUI and headless mode. TUI access lets the operator respond when an authored policy requests approval. [Claude permission settings](#claude_headless), [Codex permission settings](#codex_headless).

#### Kimi Code local interactive

Kimi local interactive support starts the interactive `kimi` TUI under backend `local_interactive`; it does not reuse or rename `kimi_headless`.

- **Process recognition:** live process inspection treats both `kimi-code` and `kimi` as supported Kimi TUI process names.
- **Role injection:** Kimi Code 2.1.1 or later loads the complete composed Houmao prompt from managed `$KIMI_CODE_HOME/SYSTEM.md` before TUI startup. Houmao preserves Kimi's built-in prompt with `${base_prompt}` and does not submit a role chat turn.
- **Model selection:** launch-owned Kimi model selection is projected as `--model <alias>` for fresh and resumed Kimi TUI startup.
- **Update suppression:** managed Kimi TUI launches set `KIMI_CODE_NO_AUTO_UPDATE=1` so startup does not stop on the interactive update preflight.
- **Managed skills:** Houmao does not add managed `--skills-dir` arguments to Kimi TUI launches. The maintained `--skills-dir <KIMI_CODE_HOME>/skills` projection remains Kimi headless prompt-mode behavior.
- **Permission mode**. Unattended startup requires Kimi's native `auto` and pre-seeds the workspace-trust record. With `as_is`, set `tool_params.permission_mode` to `auto`, `yolo`, or `manual` where the selected run mode supports it, or omit the field to use the native setting. The private `config.toml` records the resolved mode. Houmao passes native `--auto` or `--yolo` flags where applicable.
- **`start` and `restart` continuation:** `tool_last_or_new` maps to `kimi --continue`; `exact` maps to `kimi --session <session_id>`. The runtime never uses bare `kimi --session` for managed `start` or `restart` because that opens Kimi's interactive picker.
- **Resume behavior:** Kimi Code 2.1.1 or later accepts `--auto` or `--yolo` with `--continue` or `--session <session_id>`. Houmao verifies `SYSTEM.md` before startup and preserves the exact session and configured model. An explicit `manual` mode requires a fresh TUI chat because Kimi restores saved permission on continuation and exposes no manual CLI switch.

### claude_headless

**Source:** `backends/claude_headless.py`

Runs Claude Code CLI in headless mode (`claude -p --verbose`). Output is captured programmatically rather than displayed in an interactive terminal.

- **Session class:** `ClaudeHeadlessSession` (extends `HeadlessInteractiveSession`)
- **Resume:** `--continue` resumes the provider's latest stored conversation; `--resume <session_id>` resumes an exact provider session.
- **Role injection:** when the role prompt is non-empty, Houmao passes `--append-system-prompt <prompt>` and sends one bootstrap message on the first turn. Empty prompts skip both startup inputs.
- **Startup permissions**. Unattended mode requires `bypassPermissions`. With `as_is`, `tool_params.permission_mode` selects `default`, `acceptEdits`, `plan`, `dontAsk`, `auto`, or `bypassPermissions`. An omission uses the native baseline. Houmao applies the resolved value through `settings.json` and the native startup options. Claude's managed policy and explicit permission rules still apply. [Claude permission modes](https://code.claude.com/docs/en/permissions#permission-modes)
- **Use case:** automated pipelines, batch processing, and non-interactive agent orchestration.

### codex_headless

**Source:** `backends/codex_headless.py`

Runs Codex CLI in headless mode (`codex exec --json`). Produces structured JSON output for programmatic consumption.

- **Session class:** `CodexHeadlessSession` (extends `HeadlessInteractiveSession`)
- **Resume:** `resume --last` asks Codex to continue its latest stored chat; `resume <session_id>` resumes an exact provider session.
- **Role injection:** when the role prompt is non-empty, Houmao passes `-c developer_instructions=<prompt>`. Empty prompts skip the developer-instructions flag.
- **Startup permissions:** `tool_params.sandbox_mode` accepts `read-only`, `workspace-write`, and `danger-full-access`. `tool_params.approval_policy` accepts `never`, `on-request`, and `untrusted`. Houmao writes resolved settings to the private home and adds final config options so workspace settings cannot replace them. `unattended` fills omissions with `danger-full-access` and `never`. `as_is` uses the native baseline for omissions. [Launch Policy](../build-phase/launch-policy.md).
- **Use case:** automated pipelines, structured output processing, and non-interactive agent orchestration.

### kimi_headless

**Source:** `backends/kimi_headless.py`

Runs Kimi Code CLI in prompt mode (`kimi -p <prompt> --output-format stream-json`).

- **Session class:** `KimiHeadlessSession` (extends `HeadlessInteractiveSession`)
- **Auth lanes:** managed Kimi homes use `KIMI_CODE_HOME` and native `config.toml` for API-based or OAuth-based providers. API keys can come from a private credential input referenced by `api_key_env`. Imported OAuth providers use the matching token file. [Kimi Native Configuration](../build-phase/launch-policy.md#kimi-native-configuration)
- **Managed skills:** Houmao-owned Kimi skills project into top-level `skills`, and managed launches pass `--skills-dir <KIMI_CODE_HOME>/skills` so they do not depend on user-global skill discovery.
- **Resume:** `--continue` asks Kimi to continue the latest stored session for the working directory; `--session <session_id>` resumes an exact provider session. Resume stays bound to the same recorded working directory/project context.
- **Permission mode:** Kimi's native `-p` entrypoint always uses `auto`. Select TUI, service, or Web for an explicit `manual` or `yolo` mode.
- **Role injection:** managed-home native `SYSTEM.md`, verified before each fresh or resumed provider start. A promptless build removes a stale file.
- **Use case:** automated pipelines and non-interactive agent orchestration for Kimi Code.

Managed Kimi headless and TUI support starts at version 2.1.1 and has no upper version limit. Both modes force `KIMI_CODE_LEGACY_FLAG=0`, reject explicit or project agent profiles that outrank `SYSTEM.md`, and reject any `${identifier}` token in the complete effective prompt before provider launch.

#### Kimi validation checklist

- OAuth lane: create or import a Kimi auth bundle with `config.toml` and `credentials/kimi-code.json`, build or launch a managed Kimi home, and confirm `KIMI_CODE_HOME` points at that constructed home.
- API-based setup: import a credential config with the provider and model alias, then select the alias or use its native default. Inspect the private runtime TOML to verify the selected model and the retained setup preferences. Confirm the provider routing and model settings are absent from tmux.
- Skill projection: inspect the constructed home and confirm selected and Houmao-owned skills land under `skills/`.
- Native prompt projection: inspect `SYSTEM.md`, confirm it starts with `${base_prompt}`, compare its recorded effective and rendered SHA-256 digests, and confirm the first user prompt is substantive work rather than role delivery.
- First-turn capture: verify the first `stream-json` Kimi turn emits a `session.resume_hint` event and that Houmao persists its `session_id` into the managed session manifest.
- Resume behavior: send a follow-up Kimi prompt from the same working directory and confirm Houmao launches `kimi --session <persisted-session-id> -p <prompt> --output-format stream-json`; changing the working directory should fail explicitly.
- Local-interactive unattended posture: launch fresh, latest-resume, and exact-resume Kimi TUI sessions with `operator_prompt_mode = unattended`; confirm each effective command contains one strategy-owned `--auto`, the migration picker is suppressed, and no confirmation appears before managed prompts.

### dsh_web

The DSH project default starts an owned native Web host with DSH 0.2.2-rc.1 or later. The host uses a private home and loopback listener. Houmao reports the verified browser origin and session ID. The gateway uses structured native operations and tmux supervises the host. [DSH Web](dsh-web.md)

### dsh_headless

The DSH headless backend requires DSH 0.2.2-rc.3 or later. It starts one native `--profile headless` CLI worker per prompt, writes the task through private stdin, reads JSON events, and resumes the recorded native conversation by exact session ID. The managed supervisor remains available between prompts. [DSH Headless Launch and Configuration](dsh-headless.md), [DSH Headless Integrations](dsh-headless-integrations.md)

### dsh_acp

DSH service mode requires DSH 0.2.2-rc.3 or later. It keeps one native `--profile acp` process and logical session across managed turns. The manager and authenticated gateway reach the same supervised owner. [DSH ACP Service](dsh-service.md)

### Hermes

Hermes service mode uses `hermes_service` and a persistent ACP client. The `hermes_tui` backend attaches Ink to the managed conversation and uses native prompt control. The `hermes_headless` backend starts a finite JSONL client per turn. Each mode uses the daemon for its recorded managed home. [Managed Hermes](hermes-modes.md)

### kimi_acp

Kimi service mode requires Kimi Code 2.6.0 or later. The manager, gateway, and AG-UI share one native session over a private persistent ACP connection. [Kimi Code ACP Service](kimi-acp-service.md)

### kimi_web

Kimi Web requires Kimi Code 2.6.0 or later. It exposes one native conversation to the browser and Houmao's control path. The owner checks readiness before sending input and preserves Kimi's queued receipt if the browser starts a turn after the check. [Kimi Web](kimi-web.md)

### codex_app_server

Codex service mode requires Codex CLI `0.170.0` or later. The owner-private stdio service binds one native thread. Native handle, terminal status, and partial output use exact turn evidence. [Codex App-Server Service and Structured TUI](codex-app-server-service.md)
- **Role injection:** native developer instructions (same as `codex_headless`).

### codex_app_server_tui

**Source:** `backends/codex_app_server_tui.py`

Default backend for Codex `tui` mode on Codex CLI `0.170.0` or later. A detached `ServiceOwner` spawns an owner-private `codex app-server --listen unix://` bound to the private `CODEX_HOME`, verifies the handshake and bound thread, and subscribes before launching `codex resume <thread_id> --remote unix://` in tmux window `0` with `remain-on-exit on`.

- **Session class:** `CodexAppServerTuiSession` (persisted state: `CodexAppServerTuiSessionState`)
- **Control and observation:** prompt delivery, interruption, live turn activity, and usage attribution (`codex-native-turn.json`) run exclusively over the owned app-server RPC connection (`source="tui_native"`). `terminal_attachment` (`attached`, `detached`, or `unverified`) is tracked independently of `connection_ready`. Parser-only operations (`send_keys`, `/v1/tui/*` parser routes, and parser timing overrides) are unsupported.
- **Human coexistence and approvals:** persistent thread subscription tracks external human turns started in tmux and refuses managed `turn/start` while busy. `as_is` mode keeps supported approval and user-input requests pending for the human in tmux (`approval_pending=true`, `activity_phase="awaiting_permission"`, cleared on `serverRequest/resolved`); `unattended` mode enforces `approvalPolicy="never"` and `sandbox="danger-full-access"`.
- **`start`, `restart`, and `stop`:** exact continuation verifies the saved thread, rollout, private home, and workspace before resuming in a fresh owner incarnation and tmux pane; explicit `stop` terminates both the app-server owner (with adopted descendants) and the managed tmux session. [Codex App-Server Service and Structured TUI](codex-app-server-service.md)

### cao_rest (legacy/internal)

**Source:** `backends/cao_rest.py`

Legacy backend that delegated session management to an external REST API. Public operator starts for this backend are retired and fail with migration guidance.

- **Role injection:** profile-based injection via the external server.
- **Note:** standalone operator use of `backend='cao_rest'` is retired in favor of maintained `houmao-mgr` local/headless flows and `houmao-passive-server` API workflows.

### houmao_server_rest (legacy/internal)

**Source:** removed public backend implementation; retained manifests are rejected before new session creation.

Legacy old-server-backed path. New runtime manifests with this backend are not supported.

- **Role injection:** profile-based injection via the server.
- **Note:** use maintained local/headless runtime backends or passive-server-owned headless launch APIs.

## Headless backend base class

The maintained native headless backends (`claude_headless`, `codex_headless`, `kimi_headless`, `dsh_headless`) share the `HeadlessInteractiveSession` base class.

This base class manages:

- **tmux-backed process execution:** even in headless mode, the agent process runs inside a tmux pane for uniform process management, signal delivery, and output capture.
- **Resumable session state** via `HeadlessSessionState`, which tracks:
  - `session_id` — backend-specific session/thread identifier for resume.
  - `turn_index` — number of prompt turns completed in this session.
  - `role_bootstrap_applied` — whether the first-turn role bootstrap message has been delivered.

This shared infrastructure ensures consistent behavior across headless backends for concerns like process lifecycle, output buffering, and session persistence.

## `start` and `restart` Chat-Session Mapping

`agents single ... start`, `agents single ... restart`, and `agents self restart` accept a `--chat-session-mode` selector. Stored profile restart chat-session policy does not apply to first launch or to the initial `start` of a freshly `create`d agent (`has_started = false`) unless passed explicitly, and it is distinct from gateway prompt-control chat-session selectors.

| Tool | Local interactive latest | Local interactive exact | Native headless latest | Native headless exact |
| --- | --- | --- | --- | --- |
| Claude Code | `claude --continue` | `claude --resume <session_id>` | `claude -p --continue <prompt>` | `claude -p --resume <session_id> <prompt>` |
| Codex | `codex resume --last` | `codex resume <session_id>` | `codex exec resume --last <prompt>` | `codex exec resume <session_id> <prompt>` |
| Kimi Code | `kimi --continue` | `kimi --session <session_id>` | `kimi --continue -p <prompt>` | `kimi --session <session_id> -p <prompt>` |
| DSH | Unsupported | Unsupported | Unsupported | Unsupported |

When the chat-session selector is omitted (and no stored profile policy applies, or on initial `start` with `has_started = false`), the runtime uses `new` and starts a fresh provider chat. For `codex_app_server_tui`, `start` and `restart` support `new` and `exact` (verified thread resume on a fresh owner incarnation and tmux pane) rather than `tool_last_or_new`; legacy Codex `local_interactive` `start` and `restart` require `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1`. When a local interactive `start` or `restart` resumes an existing provider chat, bootstrap-message role injection is not replayed into that chat.

## InteractiveSession protocol

All backends implement the `InteractiveSession` protocol:

```python
class InteractiveSession(Protocol):
    def send_prompt(self, prompt: str) -> list[SessionEvent]: ...
    def interrupt(self) -> SessionControlResult: ...
    def terminate(self) -> SessionControlResult: ...
    def close(self) -> None: ...
```

See [Session Lifecycle](session-lifecycle.md) for details on how the protocol is used.

## See also

- [Launch Plan](launch-plan.md) — how backend-specific launch plans are composed
- [Role Injection](role-injection.md) — per-backend role injection strategies
- [Session Lifecycle](session-lifecycle.md) — how backends are used within the session lifecycle
