## Simplified Managed-Agent Lifecycle (`create`, `launch`, `rebuild` and `start`, `stop`, `restart`, `remove`)

Houmao 3.3.0 separates managed-agent **home lifecycle** from **process lifecycle** and reduces persisted registry lifecycle states to `active`, `stopped`, and `retired`. Under `houmao-mgr project agents`, `create` materializes a managed home, memory seed, session manifest (`has_started = false`, `native_surface = null`), and non-live gateway `desired-config.json` in `stopped` (`stop_reason = "created"`) state without starting tmux, provider, or gateway processes; `launch` performs fresh birth only (`create` plus `start`); and `rebuild --agent-id <id>` re-projects Houmao-managed prompt, skill, auth, and config files onto a compatible `stopped` home (`stop_reason = "rebuilt"`) while preserving `agent_id`, provider-local history, managed memory (`houmao-memo.md` and `pages/`), and session/gateway continuity. [Session Lifecycle](https://igamenovoer.github.io/houmao/reference/run-phase/session-lifecycle/) · [Manager CLI](https://igamenovoer.github.io/houmao/reference/cli/houmao-mgr/)

Under `houmao-mgr agents single`, `start` activates a `stopped` agent (defaulting a never-started `create`d agent to a fresh `new` chat unless `--chat-session-mode` is passed), `stop` transitions active or broken runtimes to `stopped`, `restart` refreshes healthy active sessions or recovers dead gateways, degraded primary surfaces, and stale sessions, and `remove [--dry-run] [--force] [--purge]` replaces `cleanup session` while preserving managed memory and keeping `cleanup logs|mailbox`. `houmao-mgr agents self restart` handles active current-session refresh. `--executor` delegation and `ExecutorAgentLocatorV1` publication support the full new verb set, and all packaged public system skills, built-in manuals, and reference documentation are updated. [Launch Profiles](https://igamenovoer.github.io/houmao/getting-started/launch-profiles/) · [Degraded and Stale Recovery](https://igamenovoer.github.io/houmao/reference/run-phase/degraded-stale-recovery/)

## Shared `houmao-cccc-gateway` on Stock CCCC IPC and Live Administration

The optional `houmao-cccc` distribution now replaces the legacy five-patch CCCC receiver series and direct/progress tooling with the standalone authenticated `houmao-cccc-gateway` service over stock upstream CCCC daemon Unix IPC v1. Both managed agent gateway plugins and standalone `houmao-cccc --profile NAME` clients connect to the shared gateway, including across OS user boundaries and over verified remote HTTPS. [CCCC Gateway Integration](https://igamenovoer.github.io/houmao/reference/gateway/cccc/) · [CCCC Package Guide](https://github.com/igamenovoer/houmao/blob/v3.3.0/packages/houmao-cccc/README.md)

The shared CCCC gateway stores service identity, admin roster, Actor bindings, client enrollments, grants, revocations, and coordination state in private SQLite, writes a public startup snapshot (`service.json`), supports startup admin seeding (`--admin-key` or YAML `admin_keys`), and exposes revisioned live administration under `/v1/cccc/admin` for admin keys, passive Actor bindings, and client enrollments, grant updates, key rotation, and revocation with client-owned keys.

## Kimi Code `2.10.1` Compatibility Fixes

- **Git-root and linked-worktree workspace resolution.** Kimi workspace-trust pre-seeding, ACP session journal binding (`mode=service`), and hook-observation wire journal lookup now resolve `cwd`, the enclosing Git repository or worktree root, and the main repository root for linked Git worktrees while preserving strict `O_NOFOLLOW` and exact `state.json["cwd"] == workspace` checks. [Kimi ACP Service](https://igamenovoer.github.io/houmao/reference/run-phase/kimi-acp-service/)
- **Kimi TUI modal and third-party model detection.** The Kimi TUI signal detector now matches `"Trust this project?"` alongside `"Trust this folder?"` and recognizes rendered Kimi chrome for third-party models such as `deepseek/deepseek-flash`. [TUI Detectors](https://igamenovoer.github.io/houmao/reference/tui-tracking/detectors/)

## Breaking Changes and Migration

- **Retired lifecycle verbs and flags.** `agents single/self relaunch` is replaced by `agents single ... start` (for `stopped` agents), `agents single ... restart` (for `active` or broken agents), and `agents self restart`. `project agents launch --reuse-home` is replaced by `project agents rebuild --agent-id <id>` followed by `agents single --agent-id <id> start`. `project agents launch --force [keep-stale|clean]` is replaced by `stop` + `rebuild` + `start` (preserve home) or `agents single --agent-id <id> remove --force --purge` + `project agents launch` (clean slate). `agents single ... cleanup session` is replaced by `agents single ... remove [--dry-run] [--force] [--purge]`. Registry state `relaunching` is removed.
- **Legacy patched CCCC receiver removed (`houmao-cccc`).** Migrate existing patched CCCC receiver configurations and `--direct-profile` workflows to an enrolled `houmao-cccc-gateway` binding and `--profile NAME` client configuration.

## Installation

```bash
uv tool install 'houmao==3.3.0'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.3.0
```

[Compare v3.2.4 and v3.3.0](https://github.com/igamenovoer/houmao/compare/v3.2.4...v3.3.0)
