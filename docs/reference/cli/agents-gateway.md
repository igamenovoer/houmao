# houmao-mgr agents single/self gateway

Gateway lifecycle and explicit live-gateway request commands for managed agents.

```
houmao-mgr agents single --agent-id <id> gateway [OPTIONS] COMMAND [ARGS]...
houmao-mgr agents single --agent-name <name> gateway [OPTIONS] COMMAND [ARGS]...
houmao-mgr agents self gateway [OPTIONS] COMMAND [ARGS]...
```

## Scope Note

This CLI covers gateway lifecycle, Web entry, prompt and interrupt control, raw send-keys, TUI inspection, reminder control, and mail-notifier control.

Reminder operations are available through `houmao-mgr agents single --agent-id <id> gateway reminders ...`, `houmao-mgr agents single --agent-name <name> gateway reminders ...`, or `houmao-mgr agents self gateway reminders ...`.

- prompt reminders and send-keys reminders both use the same `reminders` subgroup
- the subgroup follows the same group-level target rules as the rest of the scoped gateway family
- `--pair-port` is available on selected-agent `agents single ... gateway` commands and works through the managed-agent `/houmao/agents/{agent_ref}/gateway/reminders...` proxy
- direct `/v1/reminders` remains the lower-level live gateway contract underneath the CLI

Use [Gateway Reminders](../gateway/operations/reminders.md) for the reminder behavior model and [Protocol And State Contracts](../gateway/contracts/protocol-and-state.md) for the exact HTTP payloads.

## Commands

### Launch and Recovery

The runtime starts the gateway before a managed launch succeeds. Select deployment settings and plugins on the `create`, `launch`, or `rebuild` command. A `--no-gateway` create or launch creates a permanent bare session. Live attach and detach return migration guidance. Use scoped `restart` after a gateway failure. [Gateway Lifecycle](../gateway/operations/lifecycle.md)

### `status`

Use the verified live gateway to inspect runtime status. A healthy foreground gateway reports its tmux window index. Recover an unreachable managed target through `agents single ... restart`.

```
houmao-mgr agents single --agent-id <id> gateway status [OPTIONS]
```

| Option | Description |
|---|---|
| `--pair-port INTEGER` | Houmao pair authority port to use for explicit managed-agent targeting. |

### `web-entry`

Request a one-time browser entry link for a live managed Web agent with an attached gateway. Run the command in the execution owner's context. A gateway with a valid empty admin roster issues the link without a signer. When keys are enrolled, select an enrolled admin signer with `admin_signer_path` in the gateway deployment.

```bash
houmao-mgr agents single --agent-id "$agent_id" gateway web-entry
houmao-mgr --print-json agents single --agent-id "$agent_id" gateway web-entry
```

Both outputs contain `url` and `expires_at_utc`. The URL is a bearer secret valid for 60 seconds and one redemption. Open it in a browser that can reach both the owner-local gateway and the native Web app. `web-entry` uses the direct owner-local gateway. Select the agent by ID or name under `agents single`. [Open a Live Web Agent](../gateway/operations/access.md#open-a-live-web-agent)

### `terminal-entry`

Request a one-time browser link to a managed agent's tmux terminal through its running gateway. Run the command in the execution owner's context. Select the agent by ID or name under `agents single`.

```bash
houmao-mgr agents single --agent-id "$agent_id" gateway terminal-entry
houmao-mgr --print-json agents single --agent-name "$agent_name" gateway terminal-entry --interact
```

The default `view` mode uses unsigned owner-local access and opens a read-only terminal regardless of admin roster status. `--interact` uses unsigned open admin authority when the gateway verifies an empty roster and you omit `--signer`. On a keyed gateway, use the deployment's `admin_signer_path` or pass `--signer <absolute-path>` for a currently enrolled administrator. If you supply a signer on an open gateway, the gateway verifies that proof. A refusal ends the attempt, and an unavailable admin policy prevents interactive entry.

The command prints `url`, `mode`, and `expires_at_utc`. Keep the URL private as a single-use bearer secret and open it in a browser that can reach the same owner-local gateway. If a managed gateway dies, recover the agent with `agents single ... restart`.

### Control Prompt and Interrupt

Use `agents single --agent-id ID control prompt --text TEXT` for verbatim input and `control interrupt` to interrupt execution. Immediate dispatch is the default. Choose `--dispatch queued` for supported durable queue admissions. A bare target supports same-host immediate control. Service-mode targets and structured `codex_app_server_tui` targets default to unbounded turn budgets while the owner and native transport stay healthy; pass `--turn-timeout-seconds <seconds>` or `--inactivity-timeout-seconds <seconds>` when a hard wall-clock or idle-model cap is desired (inactivity pauses during active tools, and expiration sends native cancellation before uncertainty). Other non-Web targets reject those flags with HTTP 422. Live native progress appears on `agents single --agent-id ID state` and `gateway status` through `activity_phase`, `last_activity_at_utc`, `activity_sequence`, `active_tool_count`, and (for structured native TUIs) `approval_pending` and independent `terminal_attachment`. A queued receipt identifies the accepted operation. Use the saved turn ID for headless status, events, stdout and stderr.

### `send-keys`

Submit the explicit gateway raw control-input path for one managed agent. Structured native TUI backends (`codex_app_server_tui` and `hermes_tui`), persistent services, and Web targets reject `send-keys` with HTTP 501 `unsupported_capability`; use `control prompt` and `control interrupt` for semantic control, and `gateway terminal-entry` or tmux attachment for human terminal handoff.

```
houmao-mgr agents single --agent-id <id> gateway send-keys [OPTIONS]
```

| Option | Description |
|---|---|
| `--sequence TEXT` | Raw control-input sequence to deliver through the live gateway. **Required.** |
| `--escape-special-keys` | Treat the entire sequence literally instead of parsing `<[key-name]>` tokens. |
| `--pair-port INTEGER` | Houmao pair authority port override for explicit gateway raw control input. |

### `reminders`

Gateway reminder lifecycle and inspection commands.

```
houmao-mgr agents single --agent-id <id> gateway reminders [OPTIONS] COMMAND [ARGS]...
```

| Subcommand | Description |
|---|---|
| `list` | Show the live gateway reminder set for one managed agent. |
| `get` | Show one live gateway reminder for one managed agent. |
| `create` | Create one live gateway reminder for one managed agent. |
| `set` | Update one live gateway reminder for one managed agent. |
| `remove` | Delete one live gateway reminder for one managed agent. |

Reminder ranking stays numeric:

- `--ranking <int>` uses an exact rank
- `--before-all` computes one less than the smallest current live ranking
- `--after-all` computes one more than the largest current live ranking

Create requires exactly one of those ranking modes. `set` preserves the current ranking unless one of them is supplied.

#### `reminders list`

Show the live reminder set, including `effective_reminder_id` and the current blocked-versus-effective ordering.

```
houmao-mgr agents single --agent-id <id> gateway reminders list [OPTIONS]
```

| Option | Description |
|---|---|
| `--pair-port INTEGER` | Houmao pair authority port override for reminder listing. |

#### `reminders get`

Show one live reminder while also reporting the set's current `effective_reminder_id`.

```
houmao-mgr agents single --agent-id <id> gateway reminders get [OPTIONS]
```

| Option | Description |
|---|---|
| `--reminder-id TEXT` | Reminder id to inspect. **Required.** |
| `--pair-port INTEGER` | Houmao pair authority port override for reminder lookup. |

#### `reminders create`

Create one live reminder through the managed-agent gateway surface.

```
houmao-mgr agents single --agent-id <id> gateway reminders create [OPTIONS]
```

| Option | Description |
|---|---|
| `--title TEXT` | Reminder title used for inspection and reporting. **Required.** |
| `--mode [one_off\|repeat]` | Reminder mode. **Required.** |
| `--prompt TEXT` | Prompt text to submit when the reminder fires. |
| `--sequence TEXT` | Raw send-keys sequence for reminder delivery. |
| `--ensure-enter / --no-ensure-enter` | For send-keys reminders, ensure one trailing Enter unless explicitly disabled. Default: `--ensure-enter`. |
| `--ranking INTEGER` | Explicit numeric ranking. Lower numbers win. |
| `--before-all` | Compute ranking as one less than the smallest current reminder ranking. |
| `--after-all` | Compute ranking as one more than the largest current reminder ranking. |
| `--paused / --no-paused` | Create the reminder paused or active. Default: `--no-paused`. |
| `--start-after-seconds FLOAT` | Relative delivery delay in seconds. |
| `--deliver-at-utc TEXT` | Absolute UTC delivery timestamp. |
| `--interval-seconds FLOAT` | Repeat cadence in seconds. Required for repeat reminders. |
| `--pair-port INTEGER` | Houmao pair authority port override for reminder creation. |

#### `reminders set`

Patch one reminder through the CLI surface. The CLI fetches the current reminder, applies the supplied overrides, then sends the replacement to the gateway. The update receipt shows `status: updated`, `reminder_id`, `ranking`, `paused`, and the saved `next_due_at_utc` in all output modes.

Use `reminders get --reminder-id <id>` to read the updated definition or `reminders list` to see the live set and its effective reminder.

```
houmao-mgr agents single --agent-id <id> gateway reminders set [OPTIONS]
```

| Option | Description |
|---|---|
| `--reminder-id TEXT` | Reminder id to update. **Required.** |
| `--title TEXT` | Replacement reminder title. |
| `--mode [one_off\|repeat]` | Replacement reminder mode. |
| `--prompt TEXT` | Replacement prompt text. |
| `--sequence TEXT` | Replacement send-keys sequence. |
| `--ensure-enter / --no-ensure-enter` | For send-keys reminders, override the trailing Enter behavior. |
| `--ranking INTEGER` | Replacement numeric ranking. Lower numbers win. |
| `--before-all` | Recompute ranking as one less than the smallest competing reminder ranking. |
| `--after-all` | Recompute ranking as one more than the largest competing reminder ranking. |
| `--paused / --no-paused` | Override the paused state without restating the full reminder. |
| `--start-after-seconds FLOAT` | Reset next delivery to a relative delay in seconds. |
| `--deliver-at-utc TEXT` | Reset next delivery to an absolute UTC timestamp. |
| `--interval-seconds FLOAT` | Replacement repeat cadence in seconds. |
| `--pair-port INTEGER` | Houmao pair authority port override for reminder update. |

#### `reminders remove`

Delete one live reminder by id.

```
houmao-mgr agents single --agent-id <id> gateway reminders remove [OPTIONS]
```

| Option | Description |
|---|---|
| `--reminder-id TEXT` | Reminder id to delete. **Required.** |
| `--pair-port INTEGER` | Houmao pair authority port override for reminder deletion. |

### `tui`

Raw gateway-owned TUI tracking commands for parser-backed terminal targets (`local_interactive`, `cao_rest`, and `houmao_server_rest`). These commands inspect the gateway's internal TUI state tracker, which captures terminal snapshots, readiness signals, and turn boundaries for the managed agent's TUI surface. Structured native TUI backends (`codex_app_server_tui` and `hermes_tui`) reject every `gateway tui` subcommand with HTTP 501 `unsupported_capability` and point callers to `gateway status` (`/v1/status`). Pre-existing or `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1`-forced legacy Codex `local_interactive` agents continue to allow read-only inspection while emitting a deprecation warning.

```
houmao-mgr agents single --agent-id <id> gateway tui [OPTIONS] COMMAND [ARGS]...
```

| Subcommand | Description |
|---|---|
| `state` | Show raw gateway-owned live TUI state for one managed agent. |
| `history` | Show bounded raw gateway-owned TUI snapshot history for one managed agent. |
| `watch` | Poll raw gateway-owned TUI state repeatedly for one managed agent. |
| `note-prompt` | Record prompt-note provenance without submitting a queued gateway request. |

#### `tui state`

Show raw gateway-owned live TUI state for one managed agent.

```
houmao-mgr agents single --agent-id <id> gateway tui state [OPTIONS]
```

| Option | Description |
|---|---|
| `--pair-port INTEGER` | Houmao pair authority port override for explicit gateway TUI state. |

#### `tui history`

Show bounded raw gateway-owned TUI snapshot history for one managed agent. Returns the recent history buffer of TUI state snapshots maintained by the gateway tracker.

```
houmao-mgr agents single --agent-id <id> gateway tui history [OPTIONS]
```

| Option | Description |
|---|---|
| `--pair-port INTEGER` | Houmao pair authority port override for explicit gateway TUI history. |

#### `tui watch`

Poll raw gateway-owned TUI state repeatedly for one managed agent. In a TTY, clears the screen between polls for a live-updating display. When piped, emits one JSON object per poll cycle.

```
houmao-mgr agents single --agent-id <id> gateway tui watch [OPTIONS]
```

| Option | Description |
|---|---|
| `--interval-seconds FLOAT` | Polling interval for repeated TUI state inspection. Must be > 0. Default: `1.0`. |
| `--pair-port INTEGER` | Houmao pair authority port override for explicit gateway TUI watch. |

#### `tui note-prompt`

Record prompt-note provenance without submitting a queued gateway request. This annotates the gateway's TUI tracker with the prompt text for provenance tracking, but does not enqueue a prompt for the agent.

```
houmao-mgr agents single --agent-id <id> gateway tui note-prompt [OPTIONS]
```

| Option | Description |
|---|---|
| `--prompt TEXT` | Prompt text to record in the gateway-owned tracker. If omitted, piped stdin is used. |
| `--pair-port INTEGER` | Houmao pair authority port override for explicit gateway TUI prompt note. |

### `mail-notifier`

Gateway mail-notifier lifecycle and inspection commands require `--channel offline|online`. Each channel has independent configuration, appendix, scheduling, and binding-scoped compaction state. Unchanged eligible mail continues periodic reminders. Canonical mail identity does not select or reset notifier state. The mail-notifier is a background polling loop within the gateway that periodically checks the agent's mailbox for open inbox work and injects notification prompts through the gateway's request queue. It can also run opt-in context handling before a notification prompt is enqueued.

```
houmao-mgr agents single --agent-id <id> gateway mail-notifier [OPTIONS] COMMAND [ARGS]...
```

| Subcommand | Description |
|---|---|
| `status` | Show gateway mail-notifier status for one managed agent. |
| `enable` | Enable or reconfigure gateway mail-notifier behavior for one managed agent. |
| `disable` | Disable gateway mail-notifier behavior for one managed agent. |

#### `mail-notifier status`

Show the current mail-notifier status for one managed agent, including whether the notifier is enabled, the configured polling interval, effective mode, effective appendix text, effective context policies, and last-check metadata.

```
houmao-mgr agents single --agent-id <id> gateway mail-notifier status --channel <offline|online> [OPTIONS]
```

| Option | Description |
|---|---|
| `--pair-port INTEGER` | Houmao pair authority port override for explicit notifier status. |

#### `mail-notifier enable`

Enable or reconfigure the gateway mail-notifier for one managed agent. When enabled, the gateway polls the agent's mailbox at the specified interval and submits notification prompts for mail that matches the selected mode. The default `any_inbox` mode notifies for any unarchived inbox mail, including read or answered mail. The opt-in `unread_only` mode notifies only for unread unarchived inbox mail. `--appendix-text` replaces the runtime appendix appended to future notifier prompts; omit it to preserve the current appendix, or pass an empty value to clear it. `--context-error-policy` defaults to `continue_current`, so degraded context remains diagnostic and does not force reset. `--context-error-policy clear_context` is opt-in and clears context only when the live degraded diagnostic is recognized for the owning CLI tool. `--pre-notification-context-action compact` runs a supported compaction action before each notification prompt; v1 supports parser-backed legacy Codex TUI (`local_interactive`) through `/compact` and rejects structured native TUI backends (`codex_app_server_tui` and `hermes_tui`) as well as other unsupported tool or backend combinations.

```
houmao-mgr agents single --agent-id <id> gateway mail-notifier enable --channel <offline|online> [OPTIONS]
```

| Option | Description |
|---|---|
| `--interval-seconds INTEGER` | Mailbox polling interval in seconds. Must be >= 1. **Required.** |
| `--mode [any_inbox\|unread_only]` | Notification mode. Defaults to `any_inbox`. |
| `--appendix-text TEXT` | Runtime guidance appended to each generated notifier prompt. Empty string clears the stored appendix. |
| `--context-error-policy [continue_current\|clear_context]` | Degraded-context policy. Defaults to `continue_current`; `clear_context` is opt-in and applies only to recognized tool-owned degraded diagnostics. |
| `--pre-notification-context-action [none\|compact]` | Context action to run before each notification prompt. Defaults to `none`; `compact` is supported only for parser-backed legacy Codex TUI gateways. |
| `--pair-port INTEGER` | Houmao pair authority port override for explicit notifier enable. |

#### `mail-notifier disable`

Disable the gateway mail-notifier for one managed agent. The notifier stops polling and no further notification prompts are submitted until re-enabled. Disabling does not clear stored appendix text.

```
houmao-mgr agents single --agent-id <id> gateway mail-notifier disable --channel <offline|online> [OPTIONS]
```

| Option | Description |
|---|---|
| `--pair-port INTEGER` | Houmao pair authority port override for explicit notifier disable. |

## Targeting Rules

- `agents single --agent-id <id> gateway ...` and `agents single --agent-name <name> gateway ...` require exactly one explicit group-level selected-agent target. Nested gateway leaves do not repeat `--agent-id` or `--agent-name`.
- `agents single --target-tmux-session <session> gateway ...` selects a fresh local registry record by its exact tmux session alias. Use `--agent-id` if the alias is ambiguous. Pair selection and Web entry require an agent ID or friendly name.
- `agents self gateway ...` targets the caller's verified runtime manifest and uses its current gateway binding. It accepts no explicit selectors, `--current-session`, or `--pair-port`.
- `--pair-port` is only supported on selected-agent `agents single ... gateway` commands. It selects the Houmao pair authority, not the live gateway listener port. Lower-level gateway listener overrides use runtime-facing flags such as `--gateway-port`.
- Gateway TUI timing overrides take positive seconds and apply only to parser-backed trackers created at launch. Structured native TUI backends (`codex_app_server_tui` and `hermes_tui`) reject parser timing overrides at gateway startup.
- An external communication-only record can address its remote gateway through the authenticated passive proxy. Use scoped `control prompt`, `control interrupt`, or `gateway status` for supported operations.
- External targets are rejected for local gateway ownership commands such as `gateway web-entry`, `gateway terminal-entry`, `gateway send-keys`, self/current-session targeting, TUI snapshot helpers, reminders, and mail-notifier mutation.

## See Also

- [houmao-mgr](houmao-mgr.md) — parent CLI reference
- [Agent Gateway Reference](../gateway/index.md) — gateway subsystem details
- [Why Prompt Admission Uses Readiness and Pending Input](../gateway/internals/prompt-admission-and-tui-observation.md) — design rationale behind `ready-only`, stability, and `surface.pending_input`
- [Realm Controller Send-Keys](../realm_controller_send_keys.md) — raw control-input grammar and delivery semantics
