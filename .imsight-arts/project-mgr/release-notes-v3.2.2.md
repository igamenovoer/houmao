## Service Turn Liveness and Configurable Timeouts

Persistent service turns across Kimi ACP, DSH ACP, Hermes ACP, and Codex app-server no longer fail at a hardcoded 300-second settlement timeout or 360-second owner-socket read timeout. Both `turn_timeout_seconds` and `inactivity_timeout_seconds` now default to unbounded while the native service and protocol pipe remain healthy, and callers can configure either budget at launch or per prompt through manager CLI and gateway HTTP APIs. [Session Lifecycle](https://igamenovoer.github.io/houmao/reference/run-phase/session-lifecycle/) · [Agent Turns CLI](https://igamenovoer.github.io/houmao/reference/cli/agents-turn/)

During active turns, service owners emit periodic liveness heartbeats and publish bounded live activity (`activity_phase`, `active_tool_count`, `activity_sequence`, and `last_activity_at_utc`) across manager state, gateway snapshots, and AG-UI streams. Active tool calls and permission waits pause inactivity accounting. When a caller-configured timeout expires, Houmao sends attributable native cancellation (`session/cancel` or `turn/interrupt`) first and settles as `interrupted` before degrading to `uncertain`.

## AG-UI Service Streaming and Docs Redeployment

`AgUiRunService` now defaults `observation_timeout_seconds` to unbounded for service targets, streams live `ACTIVITY_SNAPSHOT` and correlated incremental progress events while `handed_off`, and detaches cleanly on client disconnect without cancelling the underlying service turn. [AG-UI Gateway Reference](https://igamenovoer.github.io/houmao/reference/gateway/ag-ui/)

Maintainers can also trigger `docs.yml` manually against a published release tag to redeploy versioned GitHub Pages output. [Release Publishing](https://igamenovoer.github.io/houmao/reference/release-publishing/)

## Installation

```bash
uv tool install 'houmao==3.2.2'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.2.2
```

[Compare v3.2.1 and v3.2.2](https://github.com/igamenovoer/houmao/compare/v3.2.1...v3.2.2)
