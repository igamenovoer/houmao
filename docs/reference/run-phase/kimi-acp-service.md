# Kimi Code ACP Service

Select `--mode service` with Kimi Code 2.6.0 or later. Houmao starts `kimi acp` in the selected workspace and private Kimi home. The supervisor verifies the peer version and ACP protocol, records its capabilities, and keeps one native session open across prompts. The native home supplies the role through `SYSTEM.md` and the selected model and authentication configuration. [Run Modes and Backends](backends.md)

```bash
houmao-mgr project agents launch --profile kimi-lab --mode service
houmao-mgr agents single --agent-id "$agent_id" control prompt --text 'Inspect the current workspace.'
houmao-mgr agents single --agent-id "$agent_id" state
```

## Control and Permissions

The manager, authenticated gateway, and AG-UI use the same prompt reservation. The service reports the bound native session, its current incarnation, readiness, and an active request when it can verify one. Gateway request state distinguishes accepted work, native transport handoff, and a settled turn. The stdio endpoint stays private.

Houmao sends ordinary text over ACP. Choose the model and permission posture before creating, launching, rebuilding, starting, or restarting. Unattended launch requires `auto`. With `as_is`, choose `auto`, `yolo`, or `manual` in `tool_params.permission_mode`, or omit the field to use Kimi's native mode. On fresh and exact resumed startup, the owner verifies the selected ACP mode. Kimi calls `manual` permission `default` in ACP. If Kimi asks for a human approval, a plan decision, or a question answer, the owner declines it. The owner advertises an empty client capability set, which keeps filesystem and terminal work with the native process.

## Exact Continuation

A failed gateway limits the managed agent to saved observations until `agents single ... restart`. Interrupt targets the current request through the exact owner. `stop` closes the owned process. `start` (from `stopped`) or `restart` (from `active`) creates a new service incarnation and checks the saved Kimi session in the current private home and workspace before resuming it.

```bash
houmao-mgr agents single --agent-id "$agent_id" stop
houmao-mgr agents single --agent-id "$agent_id" start \
  --chat-session-mode exact --chat-session-id "$native_session_id"
```

The owner uses ACP `session/resume` when the native build advertises it. Any negotiated history replay happens during binding and stays isolated from live turn activity and per-turn usage. During an active prompt, Houmao ingests correlated `session/update` notifications (`agent_thought_chunk`, `agent_message_chunk`, `tool_call`, and `tool_call_update`) into `ServiceTurnActivityV1` while keeping final assistant text and qualified per-turn usage strictly derived from the exact native journal interval. Service turns default to unbounded execution budgets while Kimi stays healthy; if a caller sets `turn_timeout_seconds` or `inactivity_timeout_seconds` and it expires, the adapter sends `session/cancel` first and settles cleanly as `interrupted` before ever degrading to `uncertain`. If transport loss or an ignored cancel leaves the outcome uncertain, inspect the original request before attempting another input. [Usage Records](usage-records.md)
