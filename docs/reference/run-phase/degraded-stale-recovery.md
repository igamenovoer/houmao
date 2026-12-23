# Degraded and Stale Active Recovery

## When Recovery Triggers

When the selected agent has an active registry record, the following commands can recover a confirmed broken tmux session.

- `houmao-mgr agents single --agent-id <id> stop`
- `houmao-mgr agents single --agent-id <id> restart`
- `houmao-mgr agents single --agent-id <id> remove --force --purge`

Houmao selects the agent and its saved execution owner and tmux socket before it probes the recorded session. Before recovery changes anything, it checks that the selected generation and owner still match.

## Probe Classification

The probe checks the exact session on its recorded socket. For an existing session it inspects the primary window at index `0` and checks the saved pane handles when available.

| Result | Evidence |
|---|---|
| `healthy` | The selected session and its required primary surface are present. |
| `degraded_missing_primary` | The selected session exists and its primary window or pane is missing. A gateway remnant may survive. |
| `stale_missing_session` | A completed query on the recorded socket confirms the session is absent. |
| Inspection unavailable | An owner mismatch, inaccessible socket, permission error, timeout, or failed query leaves the terminal condition unknown. |

The probe can also report a dead pane, ambiguous primary panes, or stale saved handles. Automatic broken-active recovery requires a confirmed missing session or a missing primary surface. To tear down a surviving session, Houmao verifies the observed session ID against the agent ID and manifest path published in the session.

For unavailable inspection, verify the session from the recorded execution owner before retrying. The runtime artifacts and registry record remain available for verification.

## Recovery Flow

```mermaid
flowchart TD
    A[Operator runs stop, restart, or remove --force] --> B{Registry record active?}
    B -->|No| C[Normal command path]
    B -->|Yes| D[probe_tmux_backed_authority]
    D --> E{Classification}
    E -->|healthy| C
    E -->|inspection unavailable| L[Verify from the recorded owner]
    E -->|degraded_missing_primary| F[Degraded recovery path]
    E -->|stale_missing_session| G[Stale recovery path]
    F --> H[Kill gateway remnant]
    H --> I[Resume from preserved manifest]
    G --> J{Manifest readable?}
    J -->|Yes| I
    J -->|No| K[Fail explicitly and direct to remove --force --purge]
```

## Recovery Paths

### Degraded (`degraded_missing_primary`)

The tmux session exists and the primary window or pane is missing. A gateway remnant may still be alive.

**`agents single ... stop`**

1. Stops the verified surviving tmux session.
2. Publishes a `stopped` record when the saved manifest supports `start`.
3. Removes the broken active record when revival authority is unavailable.

**`agents single ... restart`**

1. Stops the verified surviving tmux session (including any surviving auxiliary gateway window).
2. Restarts through the saved manifest, rebuilding the primary surface and reprovisioning the gateway according to its recorded posture.
3. Directs the operator to `agents single --agent-id <id> remove --force --purge` followed by `houmao-mgr project agents launch` if the saved authority cannot support a revival.

### Stale (`stale_missing_session`)

The tmux session is entirely missing.

`stop` publishes a `stopped` record when the saved manifest supports `start`. `restart` revives a fresh live tmux container on the preserved home from that authority and republishes `active` lifecycle metadata. If the manifest authority is unreadable or unavailable, `restart` fails explicitly and directs the operator to `houmao-mgr agents single --agent-id <id> remove --force --purge` followed by `houmao-mgr project agents launch`.

## Removal Integration

`agents single ... remove --force --purge` can remove the runtime artifacts and delete the registry record for live or confirmed broken active local authority while preserving managed memory (`houmao-memo.md` and `pages/`).

- A completed probe must establish the missing session or missing primary surface on the recorded socket (or stop a verified healthy session under `--force`).
- If a session survives, `remove --force` verifies ownership and requires successful teardown before removing artifacts.
- Registry deletion (`--purge`) follows successful session-root removal or validated absence.
- With `--dry-run`, `remove` reports planned actions supported by the same evidence without mutating state.

Default `remove` on a `stopped` session deletes the session root and retires the registry record to `retired` (`relaunchable = false`). Session-scoped log and mailbox-secret maintenance remains under `agents single ... cleanup logs|mailbox`.

## See Also

- [Session Lifecycle](session-lifecycle.md): `create`, `launch`, `rebuild`, `start`, `stop`, `restart`, and `remove`
- [Managed Agent API](../managed_agent_api.md): direct agent control API surface
- [Registry Discovery and Cleanup](../registry/operations/discovery-and-cleanup.md): registry maintenance commands
