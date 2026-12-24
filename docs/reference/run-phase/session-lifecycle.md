# Session Lifecycle

Module: `src/houmao/agents/realm_controller/runtime.py` — High-level session runtime orchestration.

The session lifecycle separates **project-scoped home verbs** (`project agents create`, `project agents launch`, `project agents rebuild`) from **agent-scoped process verbs** (`agents single ... start`, `stop`, `restart`, `remove`; `agents self restart`) across three persisted registry states (`active`, `stopped`, `retired`). The `RuntimeSessionController` manages live sessions backed by persisted session manifests that enable start, resume, and restart across process lifecycles.

```mermaid
stateDiagram-v2
    [*] --> stopped: project agents create
    [*] --> active: project agents launch (create + start)
    stopped --> stopped: project agents rebuild
    stopped --> active: agents single ... start
    active --> stopped: agents single ... stop
    active --> active: agents single/self ... restart
    stopped --> retired: agents single ... remove
    active --> retired: agents single ... remove --force
    stopped --> [*]: agents single ... remove --purge
    retired --> [*]: agents single ... remove --purge
    active --> [*]: agents single ... remove --force --purge
```

On the skill surface, a human operator uses `$houmao-admin-entrypoint agent-instance ...` with an explicit target. A managed agent uses `$houmao-agent-entrypoint agent-instance ...` after self-identity verification; self-scoped follow-up defaults to verified self. Both entrypoints delegate to the parent-scoped `houmao-shared-routines->houmao-agent-instance` child.

## Run Modes and Handoff

`houmao-mgr project agents launch --mode <mode>` selects a tool's native entrypoint. The manager uses the direct selection, the stored `defaults.posture.mode`, or the project default, in that order. Prompt policy (`unattended` or `as_is`), gateway attachment, and execution owner are independent choices.

| Mode | Process and interface | Handoff |
| --- | --- | --- |
| `headless` | One native CLI worker per prompt with logical session continuation | Manager and gateway control |
| `service` | Persistent native protocol process | Manager and gateway control |
| `tui` | Native terminal UI | Verified tmux terminal target |
| `web` | Native browser application | Token-free browser origin and bound native session ID |

Claude supports `headless` and `tui`. Codex supports `headless`, `service`, and `tui` (defaulting to structured `codex_app_server_tui` on Codex CLI `0.170.0` or later), and Kimi supports all four modes. DeepSeek Harness (DSH) supports `headless`, `service`, and `web`. Hermes supports `tui`, `service`, and `headless`. Project launches default to `web` for DSH, `service` for Hermes, and `tui` for the other tools. Passive headless birth requires `headless`. The low-level Codex runtime start defaults to `headless` when both mode and backend are omitted.

Legacy Codex `local_interactive` TUI tracking is deprecated and planned for retirement. New Codex `tui` births default to `codex_app_server_tui`, and explicit `local_interactive` launches for Codex require `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` (emitting a retirement warning). Pre-existing persisted Codex `local_interactive` agents continue to allow read-only `state` inspection and `stop` without the environment variable while emitting a retirement warning, whereas `start` and `restart` (including stopped-session revival and gateway recovery) fail explicitly before mutating runtime state unless `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` is set.

Create, launch, rebuild, and inspection report `tool`, `mode`, `backend`, and `native_surface` (`native_surface` is `null` until the first live start, and `create`/`rebuild` never auto-attach to tmux). A terminal launch from a script includes a tmux attach command. A Web launch reports the native browser origin and session ID. For a routed launch, browser origins and tmux targets refer to the execution owner. Service and headless supervision panes are available for diagnostics. `start` and `restart` select the saved mode and backend even if the profile has changed (use `project agents rebuild` on a `stopped` agent to apply updated profile settings).

The launch result and agent identity share these fields. The sample uses a representative local origin and native session ID.

```json
{
  "tool": "dsh",
  "mode": "web",
  "backend": "dsh_web",
  "native_surface": {
    "kind": "web",
    "origin": "http://127.0.0.1:36733",
    "native_session_id": "session-example"
  }
}
```

The current launch plan uses schema 3, the session manifest uses schema 6, the registry record uses schema 5, and the execution locator uses schema 2. Stop RC2 agents with RC2 before switching to the current runtime, then start fresh agents. Replace `defaults.posture.headless` with an explicit mode or omit it to use the project default.

## RuntimeSessionController and Prepared Sessions

`RuntimeSessionController` manages a live agent session. Runtime entrypoints split cleanly across non-live preparation, in-place stopped-home rebuild, fresh birth, and resume:

- `prepare_runtime_session(...) -> PreparedRuntimeSession`: backs `houmao-mgr project agents create`. Persists `session_manifest.json` (`runtime.has_started = False`, `native_surface = None`, prepared `backend_state`, planned tmux binding, resolved mailboxes, and `gateway_mode`), writes `gateway_manifest.json`, `gateway/desired-config.json`, and any mail-notifier appendix when `gateway_mode == "managed"`, and publishes a `stopped` (`relaunchable = True`, `stop_reason = "created"`) registry record without spawning tmux, a provider process, or a gateway listener.
- `rebuild_stopped_session(...) -> PreparedRuntimeSession`: backs `houmao-mgr project agents rebuild --agent-id <id>`. Validates `stopped` state, same runtime root, same tool family, and unchanged `gateway_mode`, re-projects Houmao-managed home files onto the preserved home under the manifest lock while keeping `agent_id`, provider-local history, memory, `session_root`, `queue.sqlite`, and gateway access files, merges explicit gateway overrides into `desired-config.json`, and publishes `stop_reason = "rebuilt"`.
- `start_runtime_session(...) -> RuntimeSessionController`: backs fresh-birth `houmao-mgr project agents launch` (`create` followed by `start`), rejecting existing `active` or `stopped` owners for the resolved `agent_id`.
- `resume_runtime_session(...) -> RuntimeSessionController`: loads a previously persisted session manifest for inspection or control.

### Starting a new session

```python
@classmethod
def start_runtime_session(
    *,
    agent_def_dir: Path,
    brain_manifest_path: Path,
    role_name: str | None,
    runtime_root: Path | None = None,
    backend: BackendKind | None = None,
    mode: RunMode | None = None,
    working_directory: Path | None = None,
    api_base_url: str = "http://localhost:9889",
    cao_profile_store_dir: Path | None = None,
    agent_identity: str | None = None,
    agent_name: str | None = None,
    agent_id: str | None = None,
    cao_parsing_mode: CaoParsingMode | None = None,
    mailbox_transport: str | None = None,
    mailbox_root: Path | None = None,
    mailbox_principal_id: str | None = None,
    mailbox_address: str | None = None,
    mailbox_stalwart_base_url: str | None = None,
    mailbox_stalwart_jmap_url: str | None = None,
    mailbox_stalwart_management_url: str | None = None,
    mailbox_stalwart_login_identity: str | None = None,
    blueprint_gateway_defaults: BlueprintGatewayDefaults | None = None,
    gateway_auto_attach: bool = True,
    gateway_host: str | None = None,
    gateway_port: int | None = None,
    tmux_session_name: str | None = None,
    registry_launch_authority: RegistryLaunchAuthorityV1 = "runtime",
) -> RuntimeSessionController
```

Starts a new runtime session by:

1. Loading the brain manifest from `brain_manifest_path`.
2. Resolving the role package from `role_name` within the agent definition directory (or using a brain-only placeholder when `role_name` is `None`).
3. Building a `LaunchPlan` via `build_launch_plan` (see [Launch Plan](launch-plan.md)).
4. Dispatching the launch plan to the chosen backend.
5. Persisting a session manifest to the session root for later resume.

**Parameters:**

| Parameter | Description |
|---|---|
| `agent_def_dir` | Path to the agent definition directory containing roles, brains, and blueprints |
| `brain_manifest_path` | Path to the built brain manifest (JSON) from the build phase |
| `role_name` | Name of the role to apply (resolved from `roles/<role_name>/system-prompt.md`); `None` for brain-only sessions |
| `runtime_root` | Optional runtime root override; defaults to the standard resolved root |
| `backend` | Target backend (see [Backends](backends.md)); resolved from manifest if omitted |
| `working_directory` | Working directory for the agent process |
| `api_base_url` | Legacy/internal REST authority metadata; new public launches do not create `cao_rest` or `houmao_server_rest` sessions |
| `agent_identity` | Legacy agent identity string for session addressing |
| `agent_name` | Friendly managed-agent name |
| `agent_id` | Authoritative managed-agent identifier |
| `mailbox_transport` | Mailbox transport type for inter-agent messaging |
| `mailbox_root` | Filesystem mailbox root path |
| `mailbox_principal_id` / `mailbox_address` | Mailbox identity overrides |
| `mailbox_stalwart_*` | Stalwart JMAP connection parameters |
| `blueprint_gateway_defaults` | Gateway defaults from the resolved blueprint |
| `gateway_auto_attach` | Select permanent managed mode by default. Explicit false selects bare mode. |
| `gateway_host` / `gateway_port` | Listener address for a managed launch. |
| `tmux_session_name` | Explicit tmux session name override |
| `registry_launch_authority` | Authority identifier for agent registry registration (default: `"runtime"`) |

### Resuming a session

```python
@classmethod
def resume_runtime_session(
    agent_def_dir: Path,
    session_manifest_path: Path,
    read_only: bool = False,
) -> RuntimeSessionController
```

Resumes a previously started session from its persisted session manifest. The manifest contains all information needed to reconnect to the live agent process (or restart it if needed), including the original launch plan, backend state, and session identifiers.

**Parameters:**

| Parameter | Description |
|---|---|
| `agent_def_dir` | Path to the agent definition directory |
| `session_manifest_path` | Path to the persisted session manifest written during `start_runtime_session` |
| `read_only` | Restore saved launch intent without memory, hook, native-home, tmux, or gateway preparation |

Read-only reconstruction reads the selected credential references and persisted launch intent. It does not run provider version probes, synthesize launch policy, normalize tmux surfaces, publish session environment, or repair missing materials. Owner-side query commands use this mode. An enclosing `execution_read_only_scope()` also suppresses implicit reconstruction effects and rejects controller mutations until that scope exits; a reconstructed controller can still service a later explicit mutation under its saved owner binding.

`agents self state` and `agents self email status` verify the current manifest and generation. Managed email status requires the current gateway signer and listener. With a dead gateway, state shows saved evidence. Bare email uses the local adapter.

### Session manifest persistence

Each session writes a manifest to its session root (`<runtime-root>/sessions/<backend>/<session-id>/`) upon creation. This manifest captures:

- The original launch plan and backend configuration.
- Session identifiers (tmux session name, backend-specific session IDs).
- Gateway state and attachment information.
- Runtime artifacts and metadata.

The session root serves as the persistent root for all session-related state, including the session manifest, gateway state files, and any runtime artifacts produced during the session. The session root is distinct from the brain runtime home (which holds projected configs and skills) and from the per-agent memory root under `<active-overlay>/memory/agents/<agent-id>/`.

### Execution Owner Authority

New runtime launches record an observed execution binding independently of `agent_id`. The binding identifies the actual owner UID/GID, host and durable context ID, state roots, execution profile, and admitted controller scope. Current-account launch records existing local-user authority without changing the caller's launch environment or requiring an executor configuration file. It initializes `execution-context.json` under the resolved runtime root when the launch prepares its runtime authority.

The manifest stores the binding in `runtime.execution_binding` and the persisted launch plan. Strict validation requires those copies to agree. Resume restores the saved binding before backend reconstruction; controller operations restore it independently in each worker thread. A mismatched admitted context or actual UID/GID fails before control. `rebuild`, `start`, and `restart` keep this binding while updating live generation and surface handles. The owner lifecycle registry record publishes the same secret-free binding; discovery does not itself grant delegation rights.

### Tmux Server Authority

The manifest's `tmux.socket_path` records the absolute socket path in the execution owner's filesystem. Session, window, and pane identifiers are meaningful only on that server. Launch captures the selected socket once; resume and later controls restore that selector rather than choosing a server from a matching session name.

Command-based tmux calls, libtmux pane/session access, generated headless completion signals, passive discovery, and registry cleanup use the same recorded selector. Explicit execution scopes remove inherited `TMUX` and `TMUX_PANE` from tmux subprocess environments without changing the enclosing operator's environment. Nested and concurrent runtime scopes retain independent selectors.

Stop and cleanup address the selected agent's resources. They do not kill or restart a shared tmux server or terminate unrelated sessions. Tests create unique explicit `-S` sockets, clear both inherited tmux variables before setup, and clean up only those isolated servers. `TMUX_TMPDIR` alone does not establish isolation.

## Upgrading From Manual Session Adoption

Manual tmux adoption was available in earlier releases for existing provider TUIs and headless sessions. To identify an adopted session, find its `manifest_path` in the owning release's `houmao-mgr --print-json agents global list --state all` output or in its shared-registry record. Inspect the saved manifest for `agent_launch_authority.session_origin` or `launch_plan.metadata.session_origin` equal to `joined_tmux`. Either marker identifies retired adoption.

When upgrading a manually adopted provider, use its owning release to wind down any active gateway. To preserve the manually started process, keep its pane alive and start a fresh supported agent after the upgrade.

The new release excludes retired sessions from active discovery and control. It preserves the existing process, tmux pointers, manifest, home, workspace, conversations, and artifacts. A known address can remain visible without live gateway coordinates, and independently authorized mailbox delivery can continue. For managed control, start a fresh agent through `houmao-mgr project agents launch`.

## InteractiveSession protocol

All backends expose a common `InteractiveSession` protocol for interacting with a running agent. The `RuntimeSessionController` delegates to this protocol for prompt delivery and session control.

### send_prompt

```python
def send_prompt(prompt: str) -> list[SessionEvent]
```

Sends a user prompt to the running agent session and returns a list of `SessionEvent` objects representing the agent's response and any side effects. This is the primary interaction method for delivering work to an agent.

### interrupt

```python
def interrupt() -> SessionControlResult
```

Interrupts the agent's current operation. The specific behavior depends on the backend — headless backends may send a SIGINT to the underlying process, while interactive backends may send a Ctrl-C sequence via tmux.

### terminate

```python
def terminate() -> SessionControlResult
```

Terminates the agent session. This stops the underlying agent process and cleans up backend-specific resources. The session manifest remains on disk for inspection but the session cannot be resumed after termination.

### close

```python
def close() -> None
```

Releases resources held by the session controller without necessarily terminating the underlying agent process. Use this when detaching from a session that should continue running.

### Native Home and Refresh

Use scoped `agents single ... home` or `agents self home` to inspect the active native home. `refresh --check` observes common skill/MCP freshness without initiating reload. `refresh` chooses verified no-op, automatic future discovery, or a qualified native reload. It preserves the running agent and conversation, can have broader native extension effects, and never applies edited Houmao launch profiles or regenerates launch-derived materials. See [Native Home and Common-Plugin Refresh](native-refresh.md).

### `start` (`start_stopped_session`) and `restart`

```python
def start_stopped_session(
    *,
    chat_session: RelaunchChatSessionSelection | None = None,
) -> SessionControlResult

def restart(
    *,
    chat_session: RelaunchChatSessionSelection | None = None,
    full: bool = False,
) -> SessionControlResult
```

Process lifecycle cleanly separates starting a `stopped` session from restarting or recovering an `active` session without rebuilding the brain home. Both reuse the runtime-owned session root, existing built home, persisted launch authority, and recorded birth tmux socket:

- **`start` (`agents single ... start`, backed by `start_stopped_session()` / `revive_stopped_session()`)**: transitions `stopped -> active` for created (`stop_reason = "created"`), stopped (`stop_reason = "operator_stop"`), or rebuilt (`stop_reason = "rebuilt"`) agents. Rejects healthy `active` records (directing to `restart`) and `retired` records. When `manifest.runtime.has_started` is `False` (a freshly `create`d agent) and no explicit `--chat-session-mode` was passed, `start` skips live-body gateway recovery and forces a fresh provider chat (`new`) rather than firing a launch profile's stored restart chat-session policy. On success, Houmao flips `has_started = True` so later `stop` + `start` or `restart` cycles follow normal continuation policy. Check rollback diagnostics before retrying a failed startup.
- **`restart` (`agents single ... restart` and active-only `agents self restart`, backed by `controller.restart()`)**: handles `active` (healthy, `degraded_missing_primary`, or `stale_missing_session`) sessions and rejects `stopped` records (directing to `start`). After gateway loss on a verified live body and original CCCC registration, ordinary `restart` recovers the original signing generation and retains private launch inputs. Passing `--full` replaces the body explicitly and rotates the runtime generation and self-signing key under the runtime owner lock, restoring durable settings and the saved root context (one-off `--env-set` assignments expire at that boundary). See [Launch Environment](launch-plan.md#managed-launch-environment).

After `start` or `restart`, use `houmao-mgr agents single --agent-id ID gateway status` to verify the selected listener before submitting more work.

To apply updated launch-profile or specialist inputs while preserving provider-local home state and session/gateway continuity, stop the agent (if active), run `houmao-mgr project agents rebuild --agent-id <id> --profile <name>`, and then run `houmao-mgr agents single --agent-id <id> start`.

The optional chat-session selector (`--chat-session-mode` / `--chat-session-id`) controls provider-native startup behavior:

| Mode | Meaning |
| --- | --- |
| `new` | Start a fresh provider chat. Default when no stored policy applies, and always the default on initial `start` of a never-started `create`d agent (`has_started = false`) unless explicitly overridden. |
| `tool_last_or_new` | Ask the provider CLI to continue its latest stored chat, falling back according to that provider's native behavior. |
| `exact` | Resume the exact provider-native session ID supplied by the caller (`--chat-session-id <id>`). |

For local interactive TUI sessions, the selector is translated into startup arguments before the provider process is spawned in tmux window `0`. The maintained mappings are Claude Code `--continue` or `--resume <session_id>`, Codex `resume --last` or `resume <session_id>`, and Kimi Code `--continue` or `--session <session_id>`. For native headless sessions, `start` and `restart` record the selector as the startup/default chat-session policy for the next managed headless prompt; neither command sends a provider turn itself.

`start` and `restart` use the saved authoring inputs to resolve Claude or Codex permissions before provider startup. Claude and Codex TUI and headless startup use native configuration and CLI options. Exact Codex `codex_app_server` and `codex_app_server_tui` continuation sends the resolved approval and sandbox settings to `thread/resume` and verifies the native response before reporting readiness; in `codex_app_server_tui`, a fresh detached `ServiceOwner` binds the verified thread before launching a fresh tmux Codex TUI pane. Pre-existing legacy Codex `local_interactive` sessions refuse `start` and `restart` unless `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` is set. [Launch Policy](../build-phase/launch-policy.md), [Codex App-Server Service and Structured TUI](codex-app-server-service.md).

When a local interactive `start` or `restart` resumes an existing provider chat, the runtime does not replay bootstrap-message role injection into that resumed chat. For Kimi, it verifies and repairs the managed native system prompt before respawning the provider, without submitting any role turn.

For Kimi Code 2.1.1 or later, resumed TUI startup accepts native `--auto` or `--yolo` with `--continue` or `--session <session_id>`. Houmao preserves the selected continuation and model, validates prompt precedence, and repairs `$KIMI_CODE_HOME/SYSTEM.md` when needed. Explicit `manual` mode uses the private home default on fresh startup and requires `--chat-session-mode new` for TUI `start` or `restart`.

The Kimi TUI unattended posture requires `auto`. An `as_is` `start` or `restart` with omitted permission mode restores the native session's permission settings. Houmao sets policy through startup options before sending any managed input.

## Degraded and Stale Recovery

When a managed agent's registry record claims `active` but the underlying tmux session is broken, selected-agent `agents single ... stop`, `agents single ... restart`, and `agents single ... remove --force --purge` route through dedicated recovery helpers instead of failing with a generic unusable-target error. The runtime probes tmux authority on the recorded socket first, classifies the session as `healthy`, `degraded_missing_primary`, or `stale_missing_session`, and then dispatches to the appropriate recovery path.

The owner verifies the saved process identities before shutting down any surviving provider or gateway. Confirmed exit of an eligible managed server permits `restart` on its original socket. A separate `stop` leaves that server down. An unavailable probe or uncertain shutdown preserves the artifacts for inspection. See [Degraded and Stale Active Recovery](degraded-stale-recovery.md) for recovery and safe removal.

### Selected-Agent Exit Status

`agents single` commands `start`, `stop` and `restart` return 0 on a successful action and 1 on an unsuccessful action. This changes earlier releases that could exit 0 with `success: false`. The CLI renders one action result on standard output and sends warnings to standard error. Resolution failures may have only a diagnostic.

```bash
status=0
result=$(houmao-mgr --print-json agents single --agent-id "$agent_id" start) || status=$?
if [ "$status" -ne 0 ] && [ -n "$result" ]; then
    printf '%s\n' "$result" | jq -r '.detail // .error.message'
fi
```

Check the current lifecycle after failure. Retry `start` only after a clean rollback to `stopped` and correction of the original problem. If ownership changed or cleanup failed, inspect the remaining processes and the saved generation before attempting further changes.

## Lifecycle Flow

```mermaid
flowchart TD
    A[build-brain] -->|BrainManifest| B[prepare_runtime_session / start_runtime_session]
    B -->|create: stopped| S[Stopped prepared session]
    S -->|rebuild_stopped_session| S
    S -->|start_stopped_session| E[Live active session]
    B -->|launch: active| C[build_launch_plan]
    C --> D[Backend dispatch]
    D --> E
    E --> F{Interact}
    F -->|send_prompt| E
    F -->|interrupt| E
    F -->|restart| E
    F -->|stop| S
    S -->|remove| G[Retired or purged]
    F -->|close| H[Detached]
    B --> I[Session manifest persisted]
    I -->|resume_runtime_session| E
```

## Start session sequence

```mermaid
sequenceDiagram
    participant Op as Operator
    participant CLI as CLI
    participant RT as Runtime
    participant LP as LaunchPlan
    participant BE as Backend
    participant TM as tmux
    participant CTL as Controller
    participant MF as Manifest
    participant GW as Gateway

    Op->>CLI: start-session<br/>(manifest, role, backend)
    CLI->>RT: start_runtime_session()
    RT->>LP: build_launch_plan(request)
    LP-->>RT: LaunchPlan
    RT->>BE: create session
    BE->>TM: create managed tmux<br/>session + window
    TM-->>BE: pane handle
    BE-->>RT: InteractiveSession
    RT->>CTL: RuntimeSessionController<br/>(session, plan)
    CTL->>MF: persist_manifest()
    CTL->>GW: ensure_gateway_capability()
    CTL-->>Op: ready
```

## Resume session sequence

```mermaid
sequenceDiagram
    participant Op as Operator
    participant CLI as CLI
    participant RT as Runtime
    participant MF as Manifest
    participant LP as LaunchPlan
    participant BE as Backend
    participant TM as tmux
    participant CTL as Controller
    participant GW as Gateway

    Op->>CLI: resume(manifest_path)
    CLI->>RT: resume_runtime_session()
    RT->>MF: load_session_manifest()
    MF-->>RT: payload (V3/V4)
    RT->>LP: build_launch_plan<br/>(intent=resume_control)
    LP-->>RT: LaunchPlan
    RT->>BE: create session<br/>with resume_state
    BE->>TM: reattach existing session
    TM-->>BE: restored pane
    BE-->>RT: InteractiveSession<br/>(restored state)
    RT->>CTL: RuntimeSessionController
    CTL->>GW: ensure_gateway_capability()
    CTL-->>Op: ready
```

## Restart Sequence

```mermaid
sequenceDiagram
    participant Op as Operator
    participant CLI as CLI
    participant RT as Runtime
    participant MF as Manifest
    participant BE as Backend
    participant TM as tmux

    Op->>CLI: agents single ... restart<br/>(optional chat-session selector)
    CLI->>RT: RuntimeSessionController.restart()
    RT->>MF: read persisted session authority
    RT->>BE: restart(chat_session)
    BE->>TM: respawn provider<br/>in window 0
    TM-->>BE: provider surface restored
    BE-->>RT: SessionControlResult
    RT-->>CLI: restart result
```

## Finalized Usage and Turn Artifacts

Managed headless execution registers an accounting turn before launching the provider. When a caller omits an artifact ID, the runtime generates a unique `turn-<uuid12>` and returns it in the completion event's `turn_id`. A failed attempt can reuse the provider's numeric turn index, but its accounting ID and artifact directory remain distinct. Explicit caller-supplied IDs are preserved; conflicting reuse is rejected before another attempt can overwrite existing evidence.

Ordinary runtime, gateway, and passive-server headless artifacts live under `<session-root>/<manifest-stem>.turn-artifacts/<turn-id>/`. Passive-server submissions use their accepted submission ID as the turn ID. Accounting records for all paths enter `<session-root>/usage/records.sqlite3`.

The private accounting evidence includes:

| Artifact | Purpose |
| --- | --- |
| `usage-start.json` | Original agent/runtime/generation identity, turn ID, source binding, and verified starting boundaries/baselines. |
| `usage-final.json` | Original terminal outcome and timing, plus the frozen source cutoff used for accounting. |
| `usage-record.json` | Assembled immutable record that can be committed again after a recorder outage. |
| `usage-interrupt.json` | Interruption intent retained for consistent normal and recovered outcomes. |

Completed, failed, and interrupted headless turns produce final lifecycle records even when token metrics are unavailable. An interruption can preserve known request measurements with partial availability. Controller timeout alone leaves accounting pending while the provider process remains active.

Gateway startup and passive-server recovery resume source checkpoints and reconcile missing final records using their original evidence. `start` and `restart` do not relabel older records with the new registry generation. Provider-chat reset establishes a separate provider binding or counter epoch while preserving the runtime-session usage cursor.

Qualified TUI agents use their bound native JSONL logs and structured lifecycle markers. Direct native turns can produce native-observed records. A managed prompt whose provider-turn association is unresolved remains an explicit collection limitation rather than producing a guessed or duplicate charge.

Use gateway `GET /v1/usage` or maintained `GET /houmao/agents/{agent_ref}/usage` to read finalized history. These reads remain available during active work and retain a resumable cursor after an empty page. See [Usage Records](usage-records.md) for provider-specific scopes, collection boundaries, record examples, and recovery limits.

## Execution-Bound Lifecycle

Project `create`, `launch`, and `rebuild` can select a provisioned execution context with `--executor <name>`. Delegation occurs before project projection, credential/native-home preparation, runtime directories, or tmux creation. Delegated `create` publishes an `ExecutorAgentLocatorV1` cleanly even when `native_surface` is `null`. Later selected-agent controls enter the saved owner route rather than reconstructing a foreign manifest in the operator process. Logical agent identity, OS ownership, admitted controller scope, and live generation remain distinct.

Resume/inspect, interrupt, `rebuild`, `start`, `stop`, `restart`, and `remove` preserve the owner binding. `start` and `restart` change live generation and handles within that context; they do not migrate the agent when an execution profile changes. Stop returns owner-qualified session locators and retains the locator for later recovery or removal. Concurrent generation replacement produces a conflict; route loss or an indeterminate result never triggers automatic replay or caller-local fallback.

Every tmux operation uses the captured socket and exact agent handles. Delegated entry clears both TMUX and TMUX_PANE. Teardown affects only the selected agent and never restarts or kills the shared localhost tmux server. Owner-side control retains its existing backend/gateway contracts; interactive terminal forwarding and unbounded streaming are outside the finite execution transport.

See [agent execution contexts](execution-contexts.md) for trusted profile configuration, independent same-user credential bindings, transport limits, and failed-publication reconciliation.

## Service Mode Timing Contracts and Live Activity

Persistent owner-backed backends (`kimi_acp`, `dsh_acp`, `hermes_service`, `codex_app_server`, and `codex_app_server_tui`) separate always-finite control-plane bounds from configurable turn execution budgets:

| Timing Contract | Scope | Default | Behavior on Expiration |
| --- | --- | --- | --- |
| Startup and handshake | Process spawn, ACP initialization, and session binding | Finite (`8s` RPC / `45s` startup) | Fails launch cleanly and rolls back startup resources |
| Pre-handoff admission fence | Dispatch authorization before native write crosses the wire | Finite (`300s`) | Refuses dispatch before mutating native state |
| Owner-channel liveness | Caller UNIX socket read watchdog paired with `15s` owner heartbeats | Finite (`60s` per-frame socket read watchdog) | Detects a hung or dead owner process within ~60 seconds while resetting on every `handoff`, `progress`, or `heartbeat` frame |
| Turn execution budgets | Wall-clock `turn_timeout_seconds` and idle-model `inactivity_timeout_seconds` | Unbounded (`null` / omitted) | Sends attributable native cancellation first (`20s` cancel window) and settles as `interrupted` with a structured timeout diagnostic; degrades to `uncertain` only if cancellation fails to settle or the native pipe breaks |

Both `turn_timeout_seconds` and `inactivity_timeout_seconds` can be set as service launch defaults or per-prompt overrides (rejecting `0`, negative, boolean, or non-finite values before dispatch). Active tool executions and pending native permission waits pause `inactivity_timeout_seconds` accounting and reset the idle anchor upon completion so silent long-running commands are not mistaken for stalled models.

While a service turn is active, the owner maintains a bounded, secret-free `ServiceTurnActivityV1` summary on `service-request.json` and projects `activity_phase` (`starting`, `thinking`, `responding`, `tool_running`, `awaiting_permission`, or `cancelling`), `last_activity_at_utc`, monotonic `activity_sequence`, and `active_tool_count` onto `ManagedControlObservationV1`. High-frequency token chunks coalesce in memory and flush at most once per second while phase, tool, and permission transitions flush immediately.

## See Also

- [Launch Plan](launch-plan.md) — how launch plans are composed from brain manifests and roles
- [Backends](backends.md) — backend implementations that execute launch plans
- [Role Injection](role-injection.md) — how role prompts are delivered to agents
- [Degraded and Stale Active Recovery](degraded-stale-recovery.md) — recovery paths for broken active tmux-backed sessions
- [Usage Records](usage-records.md): finalized accounting, native-log collection, and cursor polling
