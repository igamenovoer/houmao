# Design

## Context

See [proposal.md](proposal.md) for the motivation and behavioral scope.

Houmao runs all four persistent service backends (`kimi_acp`, `dsh_acp`, `hermes_service`, and `codex_app_server`) behind one shared owner architecture (`ServiceOwner` in `service_owner.py`, `ManagedServiceSession` in `service_runtime.py`, and `DshAcpConnection` in `dsh_acp_connection.py`). Today, three coupled design defects cause long-running service turns to fail silently from the user's perspective:

1. **Conflated timing contracts**: A single hardcoded 300-second wall-clock constant (`_PROMPT_TIMEOUT` / `_TURN_TIMEOUT`) in all four providers, paired with a hardcoded 360-second UNIX socket timeout in `service_runtime.py` and a 300-second `observation_timeout_seconds` in `ag_ui/service.py`, conflates control-plane transport liveness, pre-handoff admission fencing, and user-facing turn execution budgets.
2. **Detach-without-cancel on timeout**: When 300 seconds elapse, providers catch the timeout, set `m_available = False`, and return `outcome="uncertain"` without sending `session/cancel` or `turn/interrupt`. The underlying agent keeps running in the background while the gateway latches `request_admission = "blocked_reconciliation"` and rejects every subsequent turn.
3. **Blind mid-turn transport**: Upstream ACP and app-server peers already stream `agent_thought_chunk`, `agent_message_chunk`, `tool_call`, `tool_call_update`, and Codex `item/*` notifications, yet `kimi_acp_service.py` discards all notifications (`retain_notifications=False`), `dsh_acp_service.py` and `hermes_acp_service.py` defer event publication until settlement, `ServiceOwner` never emits mid-turn progress or heartbeats over its JSONL UNIX socket, `ManagedControlObservationV1` exposes no live activity cursor, and `AgUiRunService` only re-emits service state when coarse `ServiceRequestSnapshot.state` changes.

```mermaid
flowchart LR
    Peer["Native Peer (Kimi / DSH / Hermes / Codex)"]
    Conn["DshAcpConnection (notification_sink)"]
    Tracker["ServiceActivityTracker (coalesce + throttle)"]
    Owner["ServiceOwner (_prompt + 15s heartbeat)"]
    Socket["Owner UNIX Socket (JSONL: handoff / progress / heartbeat / result)"]
    Obs["ManagedControlObservationV1 & ServiceRequestSnapshot"]
    Gateway["Gateway / CLI / Detailed State"]
    AgUi["AgUiRunService (activity_sequence diff, unbounded default)"]

    Peer -->|"session/update or item/*"| Conn
    Conn -->|"correlated frames only"| Tracker
    Tracker -->|"phase / counts / bounded events"| Owner
    Owner -->|"throttled progress + 15s heartbeat"| Socket
    Owner -->|"throttled atomic snapshot"| Obs
    Socket -->|"resets 60s read watchdog"| Gateway
    Obs -->|"GET /v1/status & state/detail"| Gateway
    Obs -->|"incremental ACTIVITY_SNAPSHOT"| AgUi
```

## Goals / Non-Goals

**Goals:**

- Separate always-finite control-plane bounds from configurable, unbounded-by-default turn execution budgets across all four service backends, the owner socket, gateway/CLI contracts, and AG-UI streams.
- Provide one uniform, thread-safe, bounded mid-turn activity model (`ServiceTurnActivityV1`) across Kimi ACP, DSH ACP, Hermes ACP, and Codex app-server without duplicating tracking logic in each provider.
- Guarantee O(time) rather than O(tokens) disk and socket traffic during high-throughput reasoning streams, while keeping silent multi-minute tool executions cleanly distinguished from stalled models.
- Make explicit caller-configured timeouts settle cleanly through native cancellation (`interrupted`) before ever degrading to `uncertain` (`blocked_reconciliation`).
- Preserve all existing attribution, history-replay isolation, usage-accounting, secret-redaction, and non-replay safety invariants.

**Non-Goals:**

- Changing parser-backed TUI tracking or headless one-shot CLI (`headless_runner.py`, `dsh_headless.py`, `hermes_headless.py`) timeout semantics; those modes have distinct process-per-turn lifecycles and remain outside this change.
- Modifying upstream Kimi, DSH, Hermes, or Codex executables or wire protocols.
- Exposing raw tool inputs, raw tool outputs, raw credentials, or unauthorized reasoning text over observations, diagnostic logs, or AG-UI streams.
- Introducing automatic prompt retry or implicit service relaunch after a genuine transport failure.

## Decisions

### Decision 1: Separate Four Orthogonal Timing Contracts

Replace the conflated 300s/360s constants with four distinct timing contracts:

| Timing Contract | Scope | Default | Configurable? | Expiration Behavior |
| --- | --- | --- | --- | --- |
| Startup and handshake | Process spawn, ACP `initialize`, session bind | Finite (`8s` RPC / `45s` startup) | Internal only | Fails launch cleanly and rolls back |
| Pre-handoff admission fence | `HeadlessDispatchControl.deadline` until native write crosses the wire | Finite (`300s`) | Internal only | Refuses dispatch before mutation; never applied after handoff |
| Owner-channel transport liveness | Caller UNIX socket read watchdog paired with `15s` owner heartbeats | Finite (`60s` socket read timeout per frame) | Internal only | Detects hung or dead owner daemon within ~60s; resets on every `handoff`, `progress`, or `heartbeat` frame |
| Turn execution budgets | `turn_timeout_seconds` (wall clock) and `inactivity_timeout_seconds` (idle model) | **`None` (unbounded)** | Yes: launch default and per-prompt override | Issues native cancel first (`_CANCEL_TIMEOUT = 20s`); settles `interrupted` on cancel closure or `uncertain` if cancel fails |

**Rationale:** Long turns fail today because turn duration and transport liveness share one timer. Driving socket liveness from periodic owner heartbeats lets a healthy turn run for hours while still catching a crashed or deadlocked owner process within one minute.

**Alternatives considered:**
- *Increase `_PROMPT_TIMEOUT` to 3600s*: Merely pushes the same surprise boundary to 60 minutes and delays dead-owner detection to an hour.
- *Set UNIX socket timeout to `None` without heartbeats*: Removes the 360s failure but allows callers to hang forever if the owner process deadlocks without closing the socket.

### Decision 2: Active Cancel-First Expiration Before Degrading to `uncertain`

When a caller explicitly specifies `turn_timeout_seconds` or `inactivity_timeout_seconds` and that budget expires while `self._connection().healthy` is true:

1. The provider records the expiration reason (`"turn_timeout"` or `"inactivity_timeout"`) on the active turn state, transitions `activity.phase` to `"cancelling"`, and invokes its existing native cancel path (`session/cancel` for Kimi/DSH/Hermes ACP, `turn/interrupt` for Codex app-server) with a finite `_CANCEL_TIMEOUT = 20.0s` settlement deadline.
2. If the peer settles cancellation within `_CANCEL_TIMEOUT` with attributable terminal evidence, the turn finishes with `outcome="interrupted"`, includes a structured diagnostic `SessionEvent` (`timeout_reason`), keeps `m_available = True`, and leaves `request_admission` open for the next prompt.
3. Only if cancellation fails to settle within `_CANCEL_TIMEOUT`, or if the native process/pipe drops, does the provider set `m_available = False` and return `outcome="uncertain"` (which latches `blocked_reconciliation` as today).

**Rationale:** Follows the least-surprising principle. If a caller asks for a 600-second turn cap, Houmao should actually stop the agent at 600 seconds and leave the session usable rather than walking away while the agent keeps spending tokens and locking the gateway.

**Alternatives considered:**
- *Keep `uncertain` on timeout*: Preserves the exact split-brain bug where Houmao marks a prompt failed while the native agent keeps editing files and blocks Turn 2.

### Decision 3: Shared `ServiceActivityTracker` and `ServiceTurnActivityV1` Across All Four Service Providers

Create a cohesive helper module `src/houmao/agents/realm_controller/backends/service_activity.py` containing:

- **`ServiceTurnActivityV1`** (strict frozen Pydantic model):
  - `phase: Literal["starting", "thinking", "responding", "tool_running", "awaiting_permission", "cancelling"]`
  - `last_activity_at_utc: str`
  - `activity_sequence: int` (monotonic per request, starting at `1` on handoff)
  - `active_tool_count: int` (`>= 0`)
  - `thought_chunks_seen: int` (`>= 0`)
  - `message_chunks_seen: int` (`>= 0`)
- **`ServiceActivityTracker`**:
  - Bound explicitly to `(request_id, session_id)` only after admission is authorized and unbound in `finally` on turn settlement. Notifications received before binding (such as `session/load` or `session/resume` history replay) or targeting a different session/turn are dropped before touching any counter or timestamp.
  - Tracks active tool call IDs in a bounded set so `active_tool_count` stays accurate across overlapping tool calls and returns `0` when all reported tools settle.
  - Coalesces high-frequency token deltas in memory and flushes to `ServiceOperationContext.report_activity(...)` immediately on phase transitions, permission waits, or tool lifecycle changes, and at most once per `_ACTIVITY_FLUSH_INTERVAL = 1.0s` during continuous `agent_thought_chunk` or `agent_message_chunk` streams.
  - Emits compact, policy-safe `SessionEvent`s (`reasoning`, `tool_call`, `tool_result`, `progress`) without retaining raw tool arguments, raw tool outputs, raw prompt text, or secrets.

Provider wiring stays thin and uniform:
- **`kimi_acp_service.py`**: Keep `retain_notifications=False` (avoiding unbounded notification queueing) and register `notification_sink=self._on_notification`. Correlate `session/update` by `sessionId == self.m_session_id` while `self.m_active` is bound; map `agent_thought_chunk`, `agent_message_chunk`, `tool_call`, `tool_call_update`. Terminal assistant text and per-turn usage remain strictly derived from `KimiJournalInterval.closure()` so live streaming never alters usage accounting.
- **`dsh_acp_service.py`**: Register `notification_sink=self._on_notification` on its `DshAcpConnection`; feed `agent_thought_chunk`, `agent_message_chunk`, `tool_call`, `tool_call_update`, and `usage_update` live into `ServiceActivityTracker` while retaining `_flushed_events()` for terminal correlation.
- **`hermes_acp_service.py`**: Feed `_retain_notification` updates (`tool_call`, `tool_call_update`, `agent_message_chunk`, and `agent_thought_chunk` when present) into `ServiceActivityTracker` and flush mid-turn via `operation.report_activity(...)`, preserving Hermes's existing rule that omits private tool titles, raw inputs, and raw outputs.
- **`codex_app_server.py`**: Feed `item/agentMessage/delta`, `item/started`, `item/completed`, and reasoning items in `_turn_event()` into `ServiceActivityTracker` alongside existing `_publish()` events.

**Rationale:** Centralizing coalescing, phase transitions, replay gating, and inactivity-clock tracking in one shared component prevents subtle behavioral drift across the four providers.

**Alternatives considered:**
- *Enable `retain_notifications=True` and drain `m_notifications` in each polling loop*: Risks unbounded queue memory during long runs if draining slows down, and duplicates parsing/throttling across four files.
- *Write every token delta directly to `service-request.json`*: Causes hundreds of atomic temp-file writes per second and quickly saturates `_MAX_FRAME`.

### Decision 4: Inactivity Watchdog Pauses During Active Tools and Permission Waits

`ServiceActivityTracker.inactivity_elapsed(now)` computes elapsed idle time since the latest attributable frame **only** when `active_tool_count == 0` and `phase not in {"awaiting_permission", "cancelling"}`. Whenever `active_tool_count` returns from `> 0` to `0` or a permission interaction completes, the tracker resets its monotonic activity anchor to `now`.

**Rationale:** Long shell commands (`nvcc`, `ncu`, test suites) legitimately produce zero ACP frames between `tool_call (in_progress)` and `tool_call_update (completed)`. Pausing inactivity accounting while a tool is running ensures `inactivity_timeout_seconds` catches genuinely wedged model streams without killing slow commands.

### Decision 5: Layered Timeout Configuration and Surface Projection

- **Configuration layering**:
  - Launch/service default: optional `turn_timeout_seconds: float | None = None` and `inactivity_timeout_seconds: float | None = None` on `ServiceOwnerConfig` (and profile/launch defaults where service execution options live).
  - Per-prompt override: optional `turn_timeout_seconds: float | None = None` and `inactivity_timeout_seconds: float | None = None` on `ServiceRequest`, `GatewayPromptControlRequestV1`, `GatewayRequestPayloadSubmitPromptV1`, and `houmao-mgr` prompt CLI flags (`--turn-timeout-seconds`, `--inactivity-timeout-seconds`).
  - Resolution rule: explicit per-prompt value (if provided) overrides launch default; omitted or `None` falls back to launch default (`None` = unbounded). Validation rejects `bool`, `<= 0`, `NaN`, and `inf` before owner reservation. Specifying these overrides against a non-service mode fails explicitly with an unsupported-option error rather than being silently ignored.
- **Owner UNIX socket framing**:
  - `ServiceOwner._prompt()` runs a lightweight heartbeat loop (every `15.0s`) emitting `{"heartbeat": {"at_utc": ..., "activity_sequence": ..., "connection_ready": ...}}` and emits `{"progress": {"activity": ...}}` on throttled activity flushes using the existing `_ServiceHandler.emit()` channel.
  - `ManagedServiceSession._exchange()` recognizes `handoff`, `progress`, and `heartbeat` non-terminal frames, forwards `progress` to an optional callback, and uses a `60.0s` per-frame socket read timeout for `"prompt"` operations (instead of `360.0s` total turn timeout).
- **Observation and AG-UI projection**:
  - Add optional `activity: ServiceTurnActivityV1 | None = None` to `ServiceRequestSnapshot` and `GatewayServiceRequestSnapshotV1`, and optional flat summary fields (`activity_phase`, `last_activity_at_utc`, `activity_sequence`, `active_tool_count`) to `ManagedControlObservationV1`. All default to `None` when idle or on non-service modes.
  - In `ag_ui/service.py`, change `observation_timeout_seconds: float | None = None` by default (computing `deadline = monotonic() + timeout` only when not `None`). Track `(emitted_service_state, emitted_activity_seq, emitted_event_count)` during `handed_off` so `AgUiEventMapper` emits fresh `ACTIVITY_SNAPSHOT` frames whenever `activity_sequence` advances and maps new correlated progress/tool/policy-permitted reasoning events incrementally, while still emitting final assistant text once on `completed`.

## Risks / Trade-offs

- **[Risk] Unbounded turns can run indefinitely if an upstream inference endpoint stalls silently** -> **Mitigation**: Live `activity_phase` and `last_activity_at_utc` immediately expose silence in `state`, `GET /v1/status`, and AG-UI; operators can opt into `inactivity_timeout_seconds` or `turn_timeout_seconds`, and explicit `interrupt` / `stop` remain responsive at all times.
- **[Risk] Disk churn from updating `service-request.json` and `last-observation.json` during token streaming** -> **Mitigation**: Throttle token-chunk disk persistence to at most once every `1.0s` (`_ACTIVITY_FLUSH_INTERVAL`) and bound retained event suffixes via existing `_retain_events`.
- **[Risk] Delayed or replayed `session/load` frames corrupting active turn activity** -> **Mitigation**: `ServiceActivityTracker` only accepts frames when explicitly bound to the active admitted `request_id` and matching `session_id`; startup replay occurs while unbound and is ignored.
- **[Risk] Leaking sensitive reasoning or tool content through live progress events** -> **Mitigation**: `ServiceTurnActivityV1` carries metadata counters and timestamps only (never raw text); any textual `reasoning` event emitted to AG-UI passes through the existing reasoning visibility policy gate, and Hermes/Codex tool projections omit raw inputs and outputs.
- **[Risk] Synchronous callers blocking longer than 300s after the default changes to unbounded** -> **Mitigation**: Document the breaking default change clearly; note that gateway `POST /v1/control/prompt` already returns asynchronously upon handoff, while synchronous `houmao-mgr` prompt callers can pass `--turn-timeout-seconds` whenever a hard cap is desired.
- **[Risk] Existing unit tests assuming a hardcoded 300s timeout failure** -> **Mitigation**: Update timeout unit tests to pass an explicit small `turn_timeout_seconds` / `inactivity_timeout_seconds` and explicitly verify both cancel-first `interrupted` settlement and cancel-ignored `uncertain` degradation.

## Migration Plan

1. Add all new fields (`activity`, `activity_phase`, `last_activity_at_utc`, `activity_sequence`, `active_tool_count`, `turn_timeout_seconds`, `inactivity_timeout_seconds`) as optional with `None` defaults so existing persisted manifests, snapshots, and gateway clients deserialize without migration scripts or schema-version breaks.
2. Roll out shared `service_activity.py` and `ServiceOwner` / `service_runtime.py` heartbeat + timeout plumbing first, then wire all four service providers (`kimi_acp`, `dsh_acp`, `hermes_service`, `codex_app_server`), followed by gateway/CLI request options and AG-UI incremental streaming.
3. Rollback, if needed, is clean because no on-disk schema is destructively modified and optional fields default to `None`.
