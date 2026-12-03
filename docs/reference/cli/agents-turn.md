# houmao-mgr agents single/self turn

Inspect persisted headless turns for a selected agent.

```
houmao-mgr agents single --agent-id <id> turn [OPTIONS] COMMAND [ARGS]...
houmao-mgr agents single --agent-name <name> turn [OPTIONS] COMMAND [ARGS]...
houmao-mgr agents self turn [OPTIONS] COMMAND [ARGS]...
```

A headless control receipt identifies the saved turn for inspection, including after the gateway or body stops.

`agents single ... turn` uses the group-level selected-agent target. `agents self turn` targets the current registered managed tmux session and accepts no explicit selector or `--port`.

## Commands

Submit input with `control prompt`. Supply `--text` or pipe the prompt on stdin. Headless targets accept request-scoped `--model` and `--reasoning-level`. Service-mode targets default to unbounded execution budgets while healthy and accept optional `--turn-timeout-seconds` and `--inactivity-timeout-seconds` overrides (positive finite seconds; inactivity accounting pauses during active tool calls, and expiration sends native cancellation before ever marking a turn uncertain). Non-service modes reject service timeout flags explicitly. Save the returned turn ID for replay.

### `status`

Show one managed headless turn status payload.

`status`, `events`, `stdout`, and `stderr` read saved artifacts from the selected headless generation. The manifest must still match the registry record and be readable by the authorized execution owner. The artifacts remain readable after the terminal is gone while the runtime keeps them.

```
houmao-mgr agents single --agent-id <id> turn status [OPTIONS] TURN_ID
```

| Argument | Description |
|---|---|
| `TURN_ID` | Identifier of the turn to inspect. |

| Option | Description |
|---|---|
| `--port INTEGER` | Houmao pair authority port to use. |

### `events`

Replay canonical managed headless turn events for one managed headless turn.

```
houmao-mgr agents single --agent-id <id> turn events [OPTIONS] TURN_ID
```

This command replays Houmao's canonical semantic event stream for the turn instead of dumping raw provider stdout. It honors the root `--print-plain`, `--print-json`, and `--print-fancy` selection and defaults to `plain + concise`.

Use `--detail detail` when you need provider provenance and raw canonical event context. Use `stdout` or `stderr` when you need the exact durable provider artifacts.

| Argument | Description |
|---|---|
| `TURN_ID` | Identifier of the turn to inspect. |

| Option | Description |
|---|---|
| `--port INTEGER` | Houmao pair authority port to use. |
| `--detail [concise\|detail]` | Canonical replay detail level. `concise` renders the stable answer/action/completion summary; `detail` includes extra structured provenance. |

### `stdout`

Print the raw persisted stdout artifact for one managed headless turn.

```
houmao-mgr agents single --agent-id <id> turn stdout [OPTIONS] TURN_ID
```

| Argument | Description |
|---|---|
| `TURN_ID` | Identifier of the turn to inspect. |

| Option | Description |
|---|---|
| `--port INTEGER` | Houmao pair authority port to use. |

This route stays raw on purpose. It returns the provider-owned stdout artifact and does not substitute canonical semantic JSON or replayed human rendering.

### `stderr`

Print the raw persisted stderr artifact for one managed headless turn.

```
houmao-mgr agents single --agent-id <id> turn stderr [OPTIONS] TURN_ID
```

| Argument | Description |
|---|---|
| `TURN_ID` | Identifier of the turn to inspect. |

| Option | Description |
|---|---|
| `--port INTEGER` | Houmao pair authority port to use. |

Like `stdout`, this command remains a raw durable-artifact inspection surface rather than a canonical event renderer.

## See Also

- [houmao-mgr](houmao-mgr.md) — parent CLI reference
- [Managed-Agent API](../managed_agent_api.md) — HTTP API surface for headless turn management
