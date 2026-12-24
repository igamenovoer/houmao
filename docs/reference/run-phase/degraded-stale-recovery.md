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
| `stale_missing_session` | A responding server confirms the exact session is absent, or the owner verifies that its managed server exited and its address has no listener. |
| Inspection unavailable | An owner mismatch, inaccessible socket, permission error, timeout, or failed query leaves the terminal condition unknown. |

The probe can also report a dead pane, ambiguous primary panes, or stale saved handles. Automatic broken-active recovery requires a confirmed missing session or a missing primary surface. To tear down a surviving session, Houmao verifies the observed session ID against the agent ID and manifest path published in the session.

For `new` and `houmao-default`, the owner checks the saved startup permission, private socket path, original PID and process birth, and an exact tmux diagnostic. The socket file may be missing or left behind. Neither a missing path nor a refused connection alone establishes exit. A live server can lose its socket. Inspection never starts a server. Older records without independent evidence, existing-only sockets and native user defaults remain unavailable if the server cannot be queried.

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
    F --> H{Can the owner verify shutdown?}
    G --> H
    H -->|No| L
    H -->|Yes| I{Saved relaunch authority usable?}
    I -->|No| K[Inspect remaining evidence before fresh launch]
    I -->|Yes| M[Commit stopped record]
    M -->|stop| N[Keep the home and leave the server alone]
    M -->|restart| O[Start the successor on the recorded socket]
    M -->|remove --force| P[Verify and remove the stopped session]
    O -->|Ready| Q[Active with configured gateway posture]
    O -->|Clean rollback| R[Correct failure and retry start]
```

## Recovery Paths

### Degraded (`degraded_missing_primary`)

The tmux session exists and the primary window or pane is missing. A gateway remnant may still be alive.

**`agents single ... stop`**

The owner verifies the surviving session against the published agent ID and manifest. It checks the generation and process identities, stops the gateway and provider, and removes the verified remnant. A usable manifest lets the owner publish a relaunchable `stopped` record.

**`agents single ... restart`**

After the same checks, the owner starts the successor and restores the primary surface and configured gateway. A bare agent stays bare.

### Stale (`stale_missing_session`)

A detached gateway can outlive its tmux session. The owner checks the gateway process birth, root and generation, and checks the Web or service owner before shutdown. Teardown needs no terminal writes. Uncertain ownership or incomplete shutdown blocks replacement and deletion. Keep the evidence available for inspection.

Use `houmao-mgr agents single --agent-id <id> restart` while the record is active. With a usable manifest this keeps the ID, home, memory, saved socket, chat selection policy, and gateway settings. The new tmux session can have a different name. A verified managed server exit needs no manual bootstrap. To leave the agent stopped, use `stop` instead.

A failed action exits nonzero and retains its diagnostic. After a clean rollback to `stopped`, correct the failure and use `houmao-mgr agents single --agent-id <id> start`. If rollback reports incomplete cleanup, verify the generation and remaining processes first. When the manifest cannot support relaunch, resolve ownership and verify shutdown before attempting `remove --force --purge` and a fresh `houmao-mgr project agents launch`. Force cannot override missing evidence.

## Removal Integration

`agents single ... remove --force --purge` can remove the runtime artifacts and delete the registry record for live or confirmed broken active local authority while preserving managed memory (`houmao-memo.md` and `pages/`).

- A completed probe must establish the missing session or missing primary surface on the recorded socket (or stop a verified healthy session under `--force`).
- If a session survives, `remove --force` verifies ownership and requires successful teardown before removing artifacts.
- Registry deletion (`--purge`) follows successful session-root removal or validated absence.
- With `--dry-run`, `remove` reports planned actions supported by the same evidence without mutating state.

Preview with `houmao-mgr agents single --agent-id <id> remove --dry-run`. Add `--purge` to preview deletion of the registry record. A busy lifecycle operation must finish before removal can proceed.

If deletion fails, check the remaining session files and the execution owner. A failed deletion leaves the registry unchanged. If deletion succeeded but the registry write failed, retry the same command, including the original purge choice. The owner checks its private receipt, the unchanged stopped generation, and the absence of the session directory. Do not start the agent from a leftover record or delete a directory that has reappeared. A changed owner or an incomplete, unverifiable session needs inspection.

Default `remove` on a `stopped` session deletes the session root and retires the registry record to `retired` (`relaunchable = false`). Session-scoped log and mailbox-secret maintenance remains under `agents single ... cleanup logs|mailbox`.

## See Also

- [Session Lifecycle](session-lifecycle.md): `create`, `launch`, `rebuild`, `start`, `stop`, `restart`, and `remove`
- [Managed Agent API](../managed_agent_api.md): direct agent control API surface
- [Registry Discovery and Cleanup](../registry/operations/discovery-and-cleanup.md): registry maintenance commands
