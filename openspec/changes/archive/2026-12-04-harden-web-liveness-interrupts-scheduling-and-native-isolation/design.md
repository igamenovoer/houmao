# Design

## Context

See [proposal.md](proposal.md) for the incident evidence and prioritized scope.

Houmao already decoupled turn duration from transport liveness for its four persistent service backends (`kimi_acp`, `dsh_acp`, `hermes_service`, and `codex_app_server`) via `ServiceActivityTracker`, `ServiceTurnActivityV1`, configurable unbounded-by-default `turn_timeout_seconds` and `inactivity_timeout_seconds`, and cancel-first timeout settlement. The two managed Web backends (`dsh_web` and `kimi_web`) were left outside that change, creating four structural gaps across the Web runtime, gateway, and fixture layers:

1. **Hardcoded DSH Web 300-second cutoff and missing receipt recovery**: `DshWebSession.send_web_prompt()` defaults to `timeout_seconds: float = 300`, gateway and runtime routes reject `turn_timeout_seconds` and `inactivity_timeout_seconds` on Web modes with HTTP 422, `managed-web.mjs` does not project mid-turn streaming or tool activity, and `owner_admission.py:_read_native_terminal()` includes `recover_kimi_web_prompt_result` for Kimi Web but has no equivalent recovery hook for DSH Web. Once a DSH Web turn crosses 300 seconds, the observer exits without cancelling, `managed_prompt_attempts` latches `state = 'uncertain'`, and `request_admission` stays `blocked_reconciliation` even after the native turn finishes.
2. **Asymmetric Web interruption admission and immediate post-interrupt reminder firing**: `gateway_service.py:create_request()` routes service, headless, and Hermes TUI interrupts to `_create_owned_interrupt()`, which bypasses `blocked_reconciliation`, whereas Web interrupts route to `_create_web_request()`, which rejects all requests with HTTP 503 whenever `status.request_admission != "open"`. Meanwhile, `POST /v1/control/interrupt` leaves overdue in-memory repeating reminders armed, so `_reminder_loop()` wakes on cancellation settlement and immediately starts a new turn.
3. **Uncoordinated idle-slot competition between mail notifier and low-priority reminders**: `_reminder_loop()` shares `self.m_lock` via `self.m_reminder_condition` and wakes immediately on every turn completion (retrying every `0.2s`), whereas `_notifier_loop()` sleeps on `self.m_stop_event.wait` for a full `interval_seconds` cycle even after recording `busy_skip` for observed open mail. Overdue continuation reminders therefore starve mail notifications indefinitely.
4. **Root-controller `chmod(0o700)` clobbering non-root `0o711` ancestor traversal**: `native_identity.py:prepare_native_identity()` grants traverse-only bits (`mode | 0o011`) on every ancestor above `DSH_HOME` and `runtime/native-dispatch/`. In `scripts/agents/test-fixtures/fixturelib/`, `_save_manager_diagnostic()` writes directly into `run_dir` (`Path(runtime).parent`) via `private_directory(root)` and `launch.py` writes `run.json` and `report.json` via `private_write()`, both of which execute `chmod(0o700)` on `run_dir` as `root:root`, severing filesystem traversal for the non-root child.

```mermaid
flowchart LR
    subgraph NativeHost["Managed DSH Web Host (Non-Root Child)"]
        Stream["agent/assistant-stream & session/event"]
        Comp["managed-web.mjs (in-memory activity + receipts)"]
        Fence["checkDispatchPermission (0o711 ancestors)"]
        Stream --> Comp
    end

    subgraph Runtime["Houmao Runtime & Gateway (Root / Owner Controller)"]
        DshWeb["DshWebSession (unbounded default, cancel-first, adaptive poll)"]
        Recover["owner_admission (recover_dsh_web_prompt_result)"]
        IntGate["POST /v1/control/interrupt (connected host + pause_reminders=true)"]
        Coord["Shared Idle Arbitrator (m_lock: notifier > reminder)"]
        Notif["_notifier_loop (idle wake on busy_skip)"]
        Rem["_reminder_loop (low-priority, yields to notifier)"]
        Comp -->|"state / receipt + activity"| DshWeb
        Comp -->|"terminal receipt proof"| Recover
        IntGate -->|"cancel active turn"| Comp
        IntGate -->|"pause active reminders"| Rem
        DshWeb -->|"idle transition"| Coord
        Coord -->|"1. pending/due mail first"| Notif
        Coord -->|"2. low-priority reminder second"| Rem
    end

    subgraph Fixtures["Fixture Helpers"]
        Auth["fixturelib/auth.py (preserve 0o011 on shared parents)"]
        Diag["run_dir/diagnostics/ (leaf 0o700)"]
        Help["manager_root_call (explicit --help structured return)"]
        Auth -.->|"preserves 0o711"| Fence
        Diag -.->|"isolates manager-error-*.txt"| Auth
    end
```

## Goals / Non-Goals

**Goals:**

- Achieve architectural parity between Web mode and service mode for turn-duration budgets, live mid-turn activity visibility, cancel-first timeout expiration, and attributable terminal reconciliation.
- Ensure emergency interruption (`POST /v1/control/interrupt`) works on every connected verified managed agent regardless of `blocked_reconciliation`, and stops overdue repeating reminders from relaunching work immediately after interruption.
- Guarantee that deferred (`busy_skip`) and due mail-notifier cycles win idle transitions ahead of low-priority ephemeral reminders while preserving live transport unread truth and binding fences.
- Protect the `0o711` non-root ancestor-traversal invariant across all controller diagnostic and metadata writes, and repair `dsh_web` receipt polling thrash, permission-fence diagnostics, and `manager_root_call` `--help` handling.
- Align Houmao's DeepSeek fixture templates and automated verification tests with `57344` (`56 * 1024`) `max_output_tokens` without weakening Houmao's explicit-metadata contract.

**Non-Goals:**

- Modifying downstream campaign scripts or skills in `rsi-kernel-study` (`agent_runtime.py`, `gateway_facade.py`, `houmao_agent_cli.py`, `mail-operations.md`, `client.py`, `qualify_team_runtime.py`, `audit_smoke.py`).
- Introducing hidden model-specific default `max_output_tokens` values inside Houmao's DSH adapter or fixture resolver.
- Changing parser-backed TUI or one-shot headless turn-timeout semantics, or modifying upstream DSH or Kimi Web binaries.
- Persisting token-level streaming deltas into `native-evidence.jsonl`, `web-receipt.json`, or usage stores.

## Decisions

### Decision 1: Unify Web Turn Budgets, Live DSH Web Activity, and Cancel-First Expiration

Replace the hardcoded 300-second DSH Web cutoff with the same layered timing contract adopted for service mode:

| Timing Contract | Scope | Default | Configurable? | Expiration Behavior |
| --- | --- | --- | --- | --- |
| Startup and host bind | Supervisor spawn, bootstrap token, native `start` | Finite (`45s`) | Internal only | Fails launch cleanly and rolls back |
| Per-RPC wire call | Individual `DshWebClient` HTTP/WS operations | Finite (`15s`) | Internal only | Reports connection failure without replaying mutations |
| Pre-handoff dispatch fence | Gateway `_dispatch_direct_web_prompt` handoff + `deadline_epoch_ms` | Finite (`5s` gateway / finite caller fence) | Internal only | Refuses admission before native insertion; never applied post-handoff |
| Cancel settlement | Waiting for native turn closure after timeout-triggered interrupt | Finite (`20s`, `DEFAULT_CANCEL_SETTLEMENT_TIMEOUT_SECONDS`) | Internal only | Settles `interrupted` if closed, else degrades to `uncertain` |
| Turn execution budgets | `turn_timeout_seconds` (wall clock) and `inactivity_timeout_seconds` (idle model) | **`None` (unbounded)** | Yes: per-prompt on gateway and manager surfaces | Issues native cancel first; settles `interrupted` before ever degrading to `uncertain` |

- **DSH Web live activity (`managed-web.mjs`)**: Subscribe to `agent/assistant-stream` (`frame.type === 'start'` sets `thinking` if not in a tool/permission wait; `frame.type === 'chunk'` increments `thought_chunks_seen` or `message_chunks_seen` and updates `phase` between `thinking` and `responding` based on chunk kind) and expand the existing `session/event` listener (`turn/start`, `step/start`, `tool/call`, `tool/result`, `assistant/message`, `step/end`, `turn/end`) while tracking active `toolCallId`s in an in-memory bounded set. Reflect `pendingInteractions(agent)` as `phase = 'awaiting_permission'` and native cancellation as `phase = 'cancelling'`. Keep this `turnActivity` object strictly in memory (never passed to `record()` or `persist()`), so `native-evidence.jsonl` stays under the 64 KiB row bound of `dsh_web_usage.py` and `WebObservation._reconcile_history()` preserves exact sequence continuity. Include `activity` (or `null` when idle) in both `state` and `receipt` RPC responses.
- **Projection onto shared models**: Add optional `activity: ServiceTurnActivityV1 | None = None` to `GatewayWebControlStateV1`, validate and propagate it in `web_observation.py`, and populate `ManagedControlObservationV1`'s existing optional flat fields (`activity_phase`, `last_activity_at_utc`, `activity_sequence`, `active_tool_count`) in `gateway_service.py:_owner_observation()` for `mode == "web"`.
- **Inactivity accounting and cancel-first expiration**:
  - In `DshWebSession.send_web_prompt()`, accept `turn_timeout_seconds: float | None = None` and `inactivity_timeout_seconds: float | None = None` (replacing `timeout_seconds: float = 300`, validated via `validate_optional_service_timeout`). Track monotonic inactivity locally against the `activity` payload returned by `client.receipt`: whenever `activity_sequence` advances or `active_tool_count` drops from `> 0` to `0` or `phase` leaves `awaiting_permission`, reset the inactivity anchor to `now`; pause inactivity while `active_tool_count > 0` or `phase in {"awaiting_permission", "cancelling"}`.
  - When an explicit `turn_timeout_seconds` or `inactivity_timeout_seconds` expires while the host process is alive, capture the operation's active turn boundary (`client.state(identity)` / receipt turn claim), call `client.interrupt(identity, turn_start_seq=..., operation_id=operation)`, and wait up to `20.0s` for terminal receipt closure. If the receipt reaches `status == "terminal"` with `result in {"aborted", "cancelled", "interrupted"}`, write `web-result.json` with `outcome = "interrupted"`, emit `service_timeout_event(reason=..., timeout_seconds=..., turn_index=...)`, settle usage accounting, and return cleanly so `request_admission` stays `open`. Only if cancellation fails to settle within `20.0s` or the host process exits does `send_web_prompt()` raise into `uncertain`.
  - In `KimiWebSession.send_web_prompt()`, accept `turn_timeout_seconds: float | None = None` (default `None`), invoke `interrupt_web_turn(..., operation_id=operation)` on explicit budget expiry with the same `20.0s` cancel-settlement window before raising `outcome_uncertain`, and reject `inactivity_timeout_seconds` explicitly in gateway/runtime validation (`HTTP 422` / `SessionManifestError`) because stock Kimi Web exposes no native streaming activity channel.
- **Gateway and CLI wiring**: Update `gateway_service.py` (`_create_web_request`, `create_request`, `control_prompt`, `_dispatch_direct_web_prompt`, `_NativeWebGatewayAdapter.submit_scoped_web_prompt`), `runtime.py` (`send_prompt`, `send_web_prompt`), `managed_agents.py`, `agents/core.py`, and `agents/gateway.py` so Web modes accept `turn_timeout_seconds` (and DSH Web accepts `inactivity_timeout_seconds`), while TUI and headless modes continue rejecting unsupported timeout overrides explicitly.

**Alternatives considered:**
- *Raise `dsh_web.py`'s default from 300s to 3600s*: Merely defers the same artificial failure to one hour, still detaches without cancelling, and fails to expose live reasoning/tool progress during 56k-token steps.
- *Support `inactivity_timeout_seconds` on Kimi Web via journal file mtime*: Kimi Web does not emit streaming token frames to its journal during reasoning, so file-mtime inactivity would falsely kill healthy long reasoning steps. Explicit rejection preserves honesty.

### Decision 2: Attributable Native Receipt Recovery for DSH Web

Mirror Kimi Web's recovery path in `owner_admission.py:_read_native_terminal()` by adding `recover_dsh_web_prompt_result(manifest_path: Path, generation_id: str, request_id: str) -> None` in `dsh_web.py`:

1. Load the active manifest and validate `manifest.backend == "dsh_web"` and `manifest.registry_generation_id == generation_id`, extracting `expected_identity = manifest.backend_state["web_identity"]`.
2. Read `turn_dir / "web-attempt.json"` and verify `operation_id == request_id` and `identity == expected_identity`.
3. Obtain the native receipt strictly matching `(operation_id, expected_identity)`:
   - First, if the bound DSH Web Host process (`native_pid`, `native_birth_token`) is live, query `client.receipt(expected_identity, request_id)` via a bounded read-only control peer.
   - Otherwise (or if the host already persisted terminal state to disk), read `home_path / "houmao-web-receipts.json"` and verify `receipt["operation_id"] == request_id` and `receipt["identity"] == expected_identity`.
4. Proceed only if `receipt["status"] in {"terminal", "abandoned"}` and `turns` satisfies `exact_web_prompt_result()` invariants (nonempty non-negative integer turn list for `completed`). Map `receipt["result"]` to `outcome` (`"completed"`, `"interrupted"`, or `"failed"`), atomically write `turn_dir / "web-result.json"`, and run `UsageService.settle_dsh_web_turn(...)` + `reconcile_dsh_web()`.
5. `_read_native_terminal()` then re-reads `exact_web_prompt_result(...)` and settles the `managed_prompt_attempts` row, clearing `blocked_reconciliation` automatically without replaying the prompt.

**Alternatives considered:**
- *Clear `uncertain` automatically whenever `active_turn is None`*: Unsafe because an idle session alone does not prove whether the original attempt was claimed, abandoned, or completed, and would skip managed usage settlement.

### Decision 3: Emergency Interrupt Admission Under `blocked_reconciliation` and Default Reminder Pausing

- **Decouple Web interrupt admission from prompt admission**:
  - In `gateway_service.py:_create_web_request()`, check `status.managed_agent_connectivity != "connected" or status.web is None` for all Web requests (returning HTTP 503 when disconnected), and require `status.request_admission == "open"` **only** when `request_payload.kind == "submit_prompt"`.
  - When `request_payload.kind == "interrupt"` and `status.managed_agent_connectivity == "connected"` with `status.web is not None`, allow interruption even if `status.request_admission == "blocked_reconciliation"`. If `status.web.active_turn is not None`, capture and cancel that exact active turn via `adapter.interrupt_captured(...)`; if `status.web.active_turn is None`, complete the interrupt request cleanly as idle without lifting `blocked_reconciliation`.
  - Also verify `_create_owned_interrupt()` for service, headless, and Hermes TUI continues allowing interruption of an `uncertain` active attempt when the underlying process or service connection is still live.
- **Pause active reminders on explicit interrupt (`pause_reminders: bool = True`)**:
  - Add `pause_reminders: bool = True` to `GatewayInterruptControlRequestV1` (strict Pydantic model, preserving backward compatibility for callers sending `{}` or `{"dispatch": "immediate"}`). Expose `--pause-reminders / --no-pause-reminders` (defaulting to pause) in `gateway_client.py` and `houmao-mgr` interrupt commands.
  - Add `_pause_active_reminders_for_interrupt(operation_id: str) -> list[str]` on the gateway runtime. Inside `control_interrupt()` (before executing or immediately upon accepting the interrupt, while holding `self.m_reminder_condition`), set `reminder.paused = True` on every registered reminder where `not reminder.paused and not reminder.delete_requested`. Emit a structured `reminder_paused_by_interrupt` event containing `operation_id` and `paused_reminder_ids`, and log the paused count.
  - Execute this pause step **before** native cancellation finishes settling so that even a fast 50ms native abort cannot race with `_reminder_loop()` waking up on idle transition. Callers who explicitly want reminders to remain armed pass `pause_reminders: false`.

```mermaid
sequenceDiagram
    participant Caller as Operator / Watchdog
    participant GW as Gateway (control_interrupt)
    participant Rem as _reminder_loop
    participant Web as DSH / Kimi Web Host

    Caller->>GW: POST /v1/control/interrupt (pause_reminders=true default)
    GW->>GW: Check connected & verified host (ignore blocked_reconciliation)
    GW->>Rem: Acquire m_reminder_condition; pause all unpaused reminders
    GW->>Web: interrupt_captured(active_turn.start_sequence)
    Web-->>GW: Turn aborted / settled
    GW-->>Caller: 200 OK (completed)
    Note over Rem: Wakes on idle, sees reminder.paused=true -> stays idle
```

**Alternatives considered:**
- *Defer repeating reminders to `now + interval_seconds` without pausing*: Leaves a race if `interval_seconds` is short or if an operator interrupts an agent to inspect output and intervene manually before the next interval. Default-pause with `pause_reminders: false` opt-out satisfies both emergency stop and manual intervention cleanly.

### Decision 4: Coordinated Idle-Delivery Arbitration (Mail Notifier Ahead of Low-Priority Reminders)

Both `self.m_reminder_condition` and a new `self.m_notifier_condition` bind to the existing `self.m_lock`, giving atomic, deadlock-free coordination between the two background schedulers:

- **Tracked state under `self.m_lock`**:
  - `self.m_notifier_pending_channels: dict[MailChannel, str]` mapping each channel that recorded `busy_skip` with eligible open mail to its `scope_key`. Cleared whenever that channel records `empty` or `enqueued`, is disabled (`delete_mail_notifier`), reconfigured (`put_mail_notifier`), or changes scope/binding.
  - `self.m_notifier_cycle_active: bool` set to `True` across `_run_notifier_cycle()` and cleared in `finally`, followed by `self.m_reminder_condition.notify_all()`.
  - `self.m_notifier_next_poll_at: dict[MailChannel, float]` storing each enabled channel's monotonic scheduled next-poll time.
  - `self.m_notifier_idle_retry_after: dict[MailChannel, float]` storing a short monotonic backoff (`1.0s`) when an idle-woken poll still hits `busy_skip` or `poll_error`, preventing hot loops against persistently busy or degraded targets.
- **Idle wakeup**: Replace isolated `self.m_reminder_condition.notify_all()` calls on turn/worker/reminder completion and shutdown with a shared helper `_notify_idle_schedulers_locked()` that calls both `self.m_notifier_condition.notify_all()` and `self.m_reminder_condition.notify_all()`.
- **Notifier loop wake condition**: `_notifier_loop()` waits on `self.m_notifier_condition` up to the earliest next scheduled poll (capped at `_NOTIFIER_IDLE_CHECK_INTERVAL_SECONDS`), and immediately runs a channel whose `channel in m_notifier_pending_channels` when `status` is open/idle/empty-queue and `now >= m_notifier_idle_retry_after.get(channel, 0.0)`. Crucially, an idle-triggered wakeup always invokes the full `_run_notifier_cycle(channel=channel)` so unread truth still comes live from the mailbox transport, binding fences remain verified, and cycle-scoped deduplication remains intact.
- **Reminder preemption gate**: In `_reminder_loop()`, before claiming the idle slot for a due effective reminder, evaluate `_notifier_claims_idle_priority_locked(now)`:
  - Returns `True` when `self.m_notifier_cycle_active` is `True`, OR any enabled channel has an eligible pending deferred-mail entry in `m_notifier_pending_channels` (past its `idle_retry_after`), OR any enabled channel has `now >= m_notifier_next_poll_at[channel]`.
  - When `True`, `_reminder_loop()` calls `self.m_notifier_condition.notify_all()`, records a rate-limited deferral (`notifier_priority`), and waits on `self.m_reminder_condition` rather than taking `active_execution = "running"`. Once the notifier finishes, either the mail wakeup occupies execution or the inbox is empty and `_reminder_loop()` immediately runs on the `notify_all()`.

**Alternatives considered:**
- *Merge `_notifier_loop` and `_reminder_loop` into one thread*: Network/JMAP mailbox polling inside `_run_notifier_cycle` can block for seconds; keeping the two threads separate while synchronizing their idle-slot claim on `self.m_lock` keeps reminder responsiveness intact when no mail notifier is enabled or due.

### Decision 5: Preserve Non-Root Ancestor Traversal (`0o711`) Across Runtime and Fixture Operations

- **Dedicated `0o700` diagnostic leaf directory**: Change `scripts/agents/test-fixtures/fixturelib/prepare.py:_save_manager_diagnostic(root, diagnostic)` to create and write inside `diagnostics_dir = root / "diagnostics"` with strict `private_directory(diagnostics_dir)` (`0o700`), never calling `chmod(0o700)` on `root` (`run_dir`). Files remain `0o600` (`tempfile.mkstemp`).
- **Traverse-preserving parent checks in `fixturelib/auth.py`**:
  - Extend `private_directory(path: Path, *, preserve_traverse: bool = False) -> None`: create missing directories with `mode=0o700`, reject symlinks and foreign owners (`st_uid != os.getuid()`), and set `mode = 0o700 | (stat.S_IMODE(info.st_mode) & 0o011)` when `preserve_traverse=True` and the directory already exists, or `0o700` otherwise. Never permit group/other read or write (`0o066`).
  - Update `private_write(path: Path, data: bytes, *, preserve_parent_traverse: bool = True)` so writing owner-private (`0o600`) files such as `run.json` and `report.json` into `run_dir` preserves an already-established `0o711` mode on `path.parent`, while explicit callers creating secret roots (`external_root("auth")`, credential bundle directories, `diagnostics/`) keep `preserve_traverse=False` (strict `0o700`).
- **Shared runtime helper and clear permission-fence diagnostics**:
  - Factor `ensure_native_ancestor_traversal(paths: Sequence[Path]) -> None` and `ancestors_allow_native_traversal(paths: Sequence[Path]) -> bool` in `src/houmao/agents/realm_controller/backends/native_identity.py` so `prepare_native_identity()` and `dsh_web.py`'s `native-dispatch` preparation enforce one consistent contract.
  - In `managed-web.mjs:checkDispatchPermission()`, inspect caught filesystem errors (`error?.code === 'EACCES' || error?.code === 'EPERM'`) and fail with a distinct secret-free diagnostic (`"Managed dispatch permission is unreadable by the native user"`) instead of swallowing the error into `"Managed dispatch permission is no longer active"`.

**Alternatives considered:**
- *Re-apply `chmod(0o711)` before every `send_web_prompt()` without fixing `fixturelib`*: Insufficient because the non-root `dsh` process also reads/writes `DSH_HOME/session.v4.jsonl` and skills mid-turn; any momentary `chmod(0o700)` on `run_dir` kills the in-flight turn immediately. Fixing the destructive `chmod` at the source is mandatory.

### Decision 6: Adaptive Receipt Polling and Change-Gated `web-receipt.json` Persistence

In `dsh_web.py:send_web_prompt()`, replace the tight `0.05s` polling loop and unconditional `write_usage_json(turn_dir / "web-receipt.json", receipt)` call with:

- An adaptive sleep cadence starting at `0.1s` and stepping up to `0.25s` after consecutive unchanged receipt polls, resetting to `0.1s` on any state/activity change or during active cancellation settlement.
- Change-gated persistence: compute a material receipt key `(status, message_id, tuple(turns), tuple((c.get("turn"), c.get("native_sequence")) for c in claims), result, end_sequence)` and invoke `write_usage_json` and `_note_managed_claims` only when the key changes, reducing disk writes during a 10-minute turn from ~12,000 atomic renames to < 10.
- Process-liveness checking (`owner_process_has_exited(state.native_pid, state.native_birth_token)`) when a receipt poll encounters a connection error or missing receipt so host death fails promptly with a clear diagnostic.

### Decision 7: Handle Explicit Click Help in `fixturelib/prepare.py:manager_root_call()`

In `scripts/agents/test-fixtures/fixturelib/prepare.py:manager_root_call()`, inspect `invocation = discover_invocation(cli, ["--print-json", *args])` using the CLI's own parser from `houmao.srv_ctrl.commands.invocation`. When `code == 0` and `invocation.explicit_help` is `True`, return a structured help dictionary:

```python
{
    "help": output.getvalue(),
    "command_path": [ctx.info_name for ctx in invocation.contexts if ctx.info_name],
}
```

All non-help invocations continue enforcing strict JSON decoding and raising `FixtureError("Managed project command did not return structured output")` on malformed output.

### Decision 8: Align DeepSeek Fixture Templates and Automated Tests With 56k (`57344`) `max_output_tokens`

- Keep `DshModel` (`src/houmao/agents/tool_params/dsh.py`) and `fixturelib/config.py` requiring explicit `max_output_tokens` with `0 < max_output_tokens <= context_window` (no hidden model-specific defaults).
- Update `tests/fixtures/agent-launch/model-pool.example.toml` (`[models.cloud_dsh]` and `[models.local_dsh]`) to use `context_window = 131072` and `max_output_tokens = 57344`, and add a realistic 56k (`57344`) note/example in `docs/reference/run-phase/dsh-headless.md`.
- Add unit tests verifying (a) `DshEffectiveToolParams` and `prepare_dsh_home` project `max_output_tokens = 57344` cleanly into `houmao-profile.patch.json` (`maxTokens` / `defaultMaxTokens`), and (b) DSH journal ingestion (`usage_adapters/dsh.py`) and `dsh_web_usage.py` handle a ~56k-token (~250 KB) single-step `assistant/message` row cleanly within `DSH_MAX_JOURNAL_ROW_BYTES` (`4 MiB`).

## Risks / Trade-offs

- **[Risk] Unbounded DSH Web turns can run indefinitely if a self-hosted inference endpoint stalls silently** -> **Mitigation**: Live `activity_phase`, `activity_sequence`, and `last_activity_at_utc` immediately surface silence on `GET /v1/status`, `GET /v1/control/web/state`, and `houmao-mgr agents single state`; operators can set explicit `inactivity_timeout_seconds` or `turn_timeout_seconds`, and `POST /v1/control/interrupt` remains unconditionally available on connected hosts.
- **[Risk] Pausing reminders by default on `POST /v1/control/interrupt` changes behavior for callers that expect repeating reminders to keep firing after an interrupt** -> **Mitigation**: Expose `pause_reminders: bool = True` on `GatewayInterruptControlRequestV1` and CLI flags (`--no-pause-reminders`), emit a structured `reminder_paused_by_interrupt` event, and document the breaking default clearly.
- **[Risk] Idle-triggered mail-notifier wakeups could spin if a mailbox transport errors or a target remains intermittently busy** -> **Mitigation**: Apply a `1.0s` per-channel `idle_retry_after` cooldown after any idle-woken `busy_skip` or `poll_error`, and fall back to the normal `interval_seconds` schedule on errors.
- **[Risk] Moving `manager-error-*.txt` into `<run_dir>/diagnostics/` breaks callers or tests asserting `diagnostic_path.parent == run_dir`** -> **Mitigation**: Update Houmao's unit tests (`tests/unit/agents/test_agent_fixture_tools.py`) and `scripts/agents/test-fixtures/README.md` directly; `diagnostic_path` continues to return the exact absolute path so external callers reading `diagnostic_path` work without modification.
- **[Risk] `managed-web.mjs` event subscriptions could encounter build differences in `agent/assistant-stream` frame fields across DSH versions** -> **Mitigation**: Inspect `frame.type` and `frame.chunk?.type` defensively with safe fallbacks to `session/event` (`turn/start`, `step/start`, `tool/call`, `tool/result`, `assistant/message`, `step/end`, `turn/end`) so older or newer DSH builds still advance `activity_sequence` and track active tools without throwing.
- **[Risk] Existing unit tests expecting a 300-second default DSH Web timeout or HTTP 422 on Web timeout overrides** -> **Mitigation**: Update those tests directly to pass explicit small `turn_timeout_seconds` / `inactivity_timeout_seconds` values and assert both cancel-first `interrupted` settlement and cancel-ignored `uncertain` degradation.

## Migration Plan

1. **Phase 1 (Architecture and Contract Fixes)**:
   - Implement DSH Web in-memory live activity tracking (`managed-web.mjs`), `GatewayWebControlStateV1.activity` / `ManagedControlObservationV1` projection (`web_observation.py`, `gateway_models.py`, `gateway_service.py`), configurable unbounded-by-default Web turn/inactivity timeouts with cancel-first expiration (`dsh_web.py`, `kimi_web.py`, `runtime.py`, gateway, CLI), and `recover_dsh_web_prompt_result` (`dsh_web.py`, `owner_admission.py`).
   - Decouple Web `POST /v1/control/interrupt` from `blocked_reconciliation` and implement default `pause_reminders: bool = True` across all gateway interrupt paths (`gateway_models.py`, `gateway_service.py`, `gateway_client.py`, CLI).
   - Implement shared idle-delivery arbitration between `_notifier_loop()` and `_reminder_loop()` (`gateway_service.py`).
   - Enforce the `0o711` non-root ancestor-traversal contract across `native_identity.py`, `fixturelib/auth.py`, and `fixturelib/prepare.py` (`<run_dir>/diagnostics/`).
2. **Phase 2 (Programming Bugfixes and 56k Configuration Support)**:
   - Apply adaptive receipt polling and change-gated `web-receipt.json` writes in `dsh_web.py`, plus permission-fence diagnostic clarity in `managed-web.mjs`.
   - Fix `manager_root_call()` explicit `--help` handling in `fixturelib/prepare.py`.
   - Update DeepSeek fixture templates and docs to `57344` (`56 * 1024`) and add `57344`-token configuration and journal tests.
3. **Compatibility and Rollback**: All new JSON/Pydantic fields (`activity`, `pause_reminders`) are optional with safe defaults, so existing persisted manifests, SQLite queues, and gateway status files deserialize cleanly without data migration. Rollback requires no destructive schema changes.
