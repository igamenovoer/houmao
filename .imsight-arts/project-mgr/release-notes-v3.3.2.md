## Managed Agent Recovery and Web Removal

Houmao 3.3.2 fixes [issue #110](https://github.com/igamenovoer/houmao/issues/110). A managed agent can recover after losing its tmux session, even when it was the last session on a Houmao-managed server.

- **Recover a running agent.** Use `restart` to restore the same agent ID, home, memory, and socket. Houmao verifies the previous gateway and provider before replacing them. To leave the agent stopped, use `stop`. Neither command requires a temporary tmux session.
- **Remove a stopped Web agent.** The default `remove` retires the registry record. Use `remove --purge` to delete it. Both preserve managed memory. If session deletion succeeds but the registry write fails, retry the same command for that agent ID.
- **Launch Kimi Web.** The supervisor uses `KIMI_CODE_HOME` and no longer requires `DSH_HOME`. It reports a home preparation error promptly without printing credentials.

See [Degraded and Stale Active Recovery](https://igamenovoer.github.io/houmao/reference/run-phase/degraded-stale-recovery/) for recovery and retry commands.

## Upgrade Notes

- **Shell scripts.** Selected-agent `start`, `stop`, and `restart` now exit 1 when the action returns `success: false`. JSON output still contains one result with the failure detail.
- **Existing sessions.** Stop active agents with the version that launched them before upgrading. Older records can lack the process identity needed to verify shutdown. Houmao blocks recovery if it cannot establish ownership or confirm server exit.

## Installation

```bash
uv tool install 'houmao==3.3.2'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.3.2
```

[Compare v3.3.1 and v3.3.2](https://github.com/igamenovoer/houmao/compare/v3.3.1...v3.3.2)
