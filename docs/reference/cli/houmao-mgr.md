# houmao-mgr

Houmao manager CLI for local projects and managed-agent workflows.

`houmao-mgr` is the primary management CLI for local lifecycle, managed agents, mailbox administration, packaged Houmao-owned system-skill installation, repo-local project overlays, and administrative tasks. The selected gateway owns live operations. The shared API proxy is `houmao-passive-server`.

## Managed Operation Discovery

Use `houmao-mgr agents self --help` offline and `houmao-mgr agents self capabilities` inside the selected runtime. The bundled CCCC integration adds live Actor chat, read-only operation reconciliation, and deferred Mail when configured on a gateway (and also ships `houmao-cccc` and `houmao-cccc-gateway`). Host lifecycle and retained policy use the manager. Live managed operations use the selected gateway. Only explicit `--no-gateway` sessions have same-host one-off control and email. [Gateway Lifecycle](../gateway/operations/lifecycle.md)

| Intent | Canonical command | HTTP |
| --- | --- | --- |
| Attributed work | `agents single --agent-id ID work submit --text TEXT` | `POST /v1/work-requests` |
| Verbatim input or interruption | `agents single --agent-id ID control prompt --text TEXT` or `control interrupt` | `POST /v1/control/prompt` or `POST /v1/control/interrupt` |
| Public integration notice | Public integration | `POST /v1/public/notices` |
| Address-based email | `agents self email list --channel online --read-state unread` | `GET /v1/email/online/messages` with signed binding and filters |
| Raw signed inspection | `internals gateway call METHOD PATH --agent-id ID` | Target gateway base URL |

## Synopsis

```
houmao-mgr [--version] [--print-plain | --print-json | --print-fancy] COMMAND [ARGS]...
```

Both `houmao-mgr --help` and bare `houmao-mgr` point to the packaged operator manual and the published documentation site at `https://igamenovoer.github.io/houmao/`.

## Root Options

| Option | Description |
|---|---|
| `--version` | Print the packaged Houmao version and exit successfully without requiring a subcommand. |
| `--print-plain` | Human-readable aligned text (default). |
| `--print-json` | Machine-readable JSON with stable formatting (`indent=2`, `sort_keys=True`). |
| `--print-fancy` | Rich-formatted output with tables, panels, and colors (requires a terminal that supports ANSI escape codes). |

`--version` is a root CLI reporting option. It prints the packaged Houmao version for the current `houmao-mgr` binary and exits successfully without running a subcommand.

## Output Style

All `houmao-mgr` commands support three output modes. Place the print flag before the command or after the final subcommand's arguments.

| Flag | Description |
|---|---|
| `--print-plain` | Human-readable aligned text (default). |
| `--print-json` | Machine-readable JSON with stable formatting (`indent=2`, `sort_keys=True`). |
| `--print-fancy` | Rich-formatted output with tables, panels, and colors (requires a terminal that supports ANSI escape codes). |

The last explicit print flag wins. Without a flag, `HOUMAO_CLI_PRINT_STYLE` selects `plain`, `json`, or `fancy` (case-insensitive). The default is `plain`. A print flag spelling used as an option value or as a positional argument after `--` stays part of the command input.

Scripts and automation that previously relied on JSON-by-default output must add `--print-json` or set `HOUMAO_CLI_PRINT_STYLE=json` to preserve machine-readable output.

## Help and Usage Errors

Use `--help` on the full command path to discover arguments and inherited options before selecting an agent, initializing a project, or connecting to a service. For example, `houmao-mgr internals gateway call --help` shows the request arguments and target selectors. Executing the request requires a verified target and peer signer.

In JSON mode, a usage error exits nonzero, leaves stdout empty, and writes one JSON document to stderr. Its `error` object includes the stable `code` (`usage_error`), `reason`, `message`, the deepest recognized `command_path`, any recognized `parameters`, and a copyable `help_command`. Parameters are declared argument and option labels. The diagnostic omits submitted values. Plain and fancy modes show human-readable Click diagnostics.

## Command Groups

### `manual`

The packaged manual gives agents concise workflow guidance, from choosing a launch target to verifying a worker's result. It works offline from any directory, including before project setup, and works without the Houmao system skills.

```text
houmao-mgr manual
houmao-mgr manual start
houmao-mgr manual start first-agent
```

The first command opens the index, the second lists the guides in the `start` catalog, and the third reads one page. Use the manual for operating decisions and each command's `--help` for its arguments and options. The root `--print-json` option returns the selected `path` and Markdown `content`.

### `admin` — Administrative commands

```
houmao-mgr admin [OPTIONS] COMMAND [ARGS]...
```

Administrative utilities for the Houmao environment.

For dedicated coverage, see [admin cleanup](admin-cleanup.md).

The canonical cleanup tree is `houmao-mgr admin cleanup registry` plus `houmao-mgr admin cleanup runtime {sessions,builds,logs,mailbox-credentials}`. Registry cleanup probes tmux-backed records locally by default and accepts `--no-tmux-check` for lease-only cleanup. Human-oriented cleanup output prints each populated action bucket line by line; use `--print-json` when you need the structured payload.

### `agents` — Scoped managed-agent operations

```
houmao-mgr agents [OPTIONS] COMMAND [ARGS]...
```

`agents` is a namespace with four explicit scopes. The root no longer exposes direct action commands such as `launch`, `list`, `join`, `prompt`, `gateway`, `mail`, `mailbox`, `turn`, `cleanup`, `start`, `stop`, `restart`, or `remove`.

For dedicated coverage of complex nested command families, see:

- [agents gateway](agents-gateway.md) - `agents single ... gateway` and `agents self gateway`
- [agents external](agents-external.md) - external-agent registry/reference onboarding
- [agents turn](agents-turn.md) - `agents single ... turn` and `agents self turn`
- [agents mail](agents-mail.md) - `agents single ... email` and `agents self email`
- [agents mailbox](agents-mailbox.md) - `agents single ... mailbox` and `agents self mailbox`

#### Subcommands

| Subcommand | Description |
|---|---|
| `global` | Zero-or-many local managed-agent registry/fleet operations. Maintained command: `list`. |
| `single --agent-id <id>` | Exactly one explicitly selected local managed-agent identity by authoritative id. |
| `single --agent-name <name>` | Exactly one explicitly selected local managed-agent identity by friendly name. |
| `self` | The caller's verified managed runtime. |
| `external` | External-agent registry/reference onboarding: `register`, `list`, `get`, `verify`, and `remove`. External lifecycle stays with the remote owner. |

#### Target Cardinality And Authority

- `agents global` does not target exactly one agent and does not accept `--agent-id` or `--agent-name`. `agents global list` reads the shared local registry (default `--state active`; accepts `--state active|stopped|retired|all`) and may include local managed agents from multiple project overlays. Persisted registry lifecycle states are `active`, `stopped`, and `retired`.
- `agents single` requires exactly one group-level selector, either `--agent-id <id>` or `--agent-name <name>`. Nested commands consume that group selector; leaf commands do not repeat it.
- `agents single` does not fall back to the current tmux session. Use `agents self ...` for the current managed session.
- `agents single` owns selected-agent process lifecycle and runtime controls: `state`, `home`, `refresh`, `control`, `work`, `start`, `stop`, `restart`, `remove`, `gateway`, `email`, `mailbox`, `memory`, `files`, `turn`, `operations`, and `cleanup` (`logs` and `mailbox`).
- `agents single --agent-id ID work submit --text TEXT` sends attributed work using the current caller’s peer signer. Choose `--source-agent-id` for another owned signer or `--unsigned` for anonymous access. `--gateway-base-url` selects a remote gateway, and `--passive-url` selects its authenticated passive proxy. Specify the expected context, generation, and listener presence for a remote gateway.
- `agents single ... start` transitions a `stopped` relaunchable agent (created via `project agents create`, stopped via `agents single ... stop`, or rebuilt via `project agents rebuild`) to `active` on its existing home and persisted gateway configuration, rejecting healthy `active` records (directing to `restart`) and `retired` records.
- `agents single ... restart` refreshes or recovers `active` (healthy, `degraded_missing_primary`, or `stale_missing_session`) agents in place without rebuilding the home, including dead-gateway recovery on a verified live body (`--full` forces a fresh provider body, runtime generation, and signing key), degraded primary rebuilds, and stale manifest revivals. It rejects `stopped` records (directing to `start`).
- `agents single ... stop`, `agents single ... restart`, and `agents single ... remove --force --purge` probe the recorded tmux socket before acting when handling degraded or stale active authority; see [Degraded and Stale Active Recovery](../run-phase/degraded-stale-recovery.md).
- `agents single ... remove [--dry-run] [--force] [--purge]` deletes the session envelope (and Hermes named-profile ownership) while preserving managed memory (`houmao-memo.md` and `pages/`). By default it requires a non-live `stopped` target and transitions the registry record to `retired` (`relaunchable = false`). `agents single ... remove --purge` deletes the registry entry completely; `--force` tears down healthy or confirmed broken `active` sessions first (`remove --force --purge` stops/tears down and deletes the record); `--dry-run` previews planned actions without mutating disk or registry state. Session-scoped log and mailbox-secret maintenance remains under `agents single ... cleanup logs|mailbox`.
- `agents self` follow-up commands use the verified current runtime as their target. Tmux-backed runtimes can prove ownership through their socket and session. Supported headless runtimes can supply their runtime manifest locator. Hermes service and TUI tools can prove self through the current managed daemon, including when Ink is detached.
- `agents self identity` reads the verified session manifest and checks the live registry generation. It works from a saved manifest and with the launch definition directory unavailable.
- `agents self` exposes `identity`, `state`, `capabilities`, `home`, `refresh`, `control`, `restart`, `gateway`, `email`, `mailbox`, `memory`, `files`, `turn`, and `operations` (plus installed plugin commands). It intentionally omits `start`, `stop`, `remove`, `cleanup`, and any effective-system-prompt retrieval command. Inspect secret-free prompt method and digest provenance in maintained manifests instead of retrieving prompt text through the manager.
- `agents self restart` refreshes only the active current session. Selected-agent `start`, `stop`, degraded/stale `restart`, and `remove` remain under `agents single --agent-id <id> ...` or `agents single --agent-name <name> ...`.
- `agents external` manages remotely owned or communication-only references. It does not expose local lifecycle commands such as `start`, `stop`, `restart`, `remove`, `control`, `gateway`, `turn`, or `cleanup` under the `external` group.

Managed-agent home lifecycle is project-scoped:

- `houmao-mgr project [--project-dir <dir>] agents create --profile <name>` (or `--specialist <name> --name <agent-name>`) materializes a managed home, memo seed, optional Agent Definition workspace, session manifest (`has_started = false`, `native_surface = null`), and non-live gateway `desired-config.json`, publishing a `stopped` (`relaunchable = true`, `stop_reason = "created"`) record without starting tmux, a provider process, or a gateway listener.
- `houmao-mgr project [--project-dir <dir>] agents launch --profile <name>` (or `--specialist <name> --name <agent-name>`) performs fresh birth only (`create` followed by `start`). It fails if an existing `active` or `stopped` agent already owns the resolved `agent_id`.
- `houmao-mgr project [--project-dir <dir>] agents rebuild --agent-id <id> --profile <name>` (or `--specialist <name>`) re-projects Houmao-managed home files onto one compatible `stopped` agent's preserved home (same runtime root and tool family), keeping `agent_id`, provider-local history, memory, and session/gateway continuity while leaving the agent `stopped` (`stop_reason = "rebuilt"`).

Root/global/single `agents launch` paths are not maintained public commands.

Project `create`, `launch`, and `rebuild` can select an already-provisioned execution owner with `--executor <name>`, and later selected-agent `start`, `stop`, `restart`, and `remove` commands preserve and route through the saved owner binding. Delegated `create` publishes an `ExecutorAgentLocatorV1` cleanly even when `native_surface` is `null`. See [agent execution contexts](../run-phase/execution-contexts.md) for trusted profile configuration, UID/credential separation, finite transport limits, and locator recovery.

#### Chat-Session Selection on `start` and `restart`

`agents single --agent-id <id> start|restart`, `agents single --agent-name <name> start|restart`, and `agents self restart` accept `--chat-session-mode` (`new`, `tool_last_or_new`, or `exact`) and `--chat-session-id <id>`:

- **Initial `start` of a freshly `create`d agent (`has_started = false`)**: omitting `--chat-session-mode` starts a fresh provider chat (`new`) rather than firing a launch profile's stored restart chat-session policy, unless `--chat-session-mode` is passed explicitly. Once live, Houmao persists `has_started = true`, so later `stop` + `start` or `restart` cycles honor the stored profile policy (or `new` when unset).
- **`tool_last_or_new`**: asks the provider CLI to continue its latest chat when supported, or start a fresh one. Example:

```bash
houmao-mgr agents single --agent-name reviewer start --chat-session-mode tool_last_or_new
houmao-mgr agents single --agent-id <id> restart --chat-session-mode tool_last_or_new
```

- **`exact`**: requires `--chat-session-id <provider-native-id>`. Houmao validates that a non-empty provider-native chat-session ID is supplied and does not imply that Houmao always infers it for TUI sessions.
- **Native headless timing**: for a native headless managed agent, `start` and `restart` record the selected chat-session policy for the next managed prompt and do not send a prompt themselves.

#### Common Scoped Paths

| Intent | Maintained path |
|---|---|
| List local managed agents across project overlays | `houmao-mgr agents global list [--state active\|stopped\|retired\|all]` |
| Inspect one selected agent | `houmao-mgr agents single --agent-id <id> state` |
| Prompt one selected agent | `houmao-mgr agents single --agent-name <name> control prompt --text <text>` |
| Prompt the current managed session | `houmao-mgr agents self control prompt --text <text>` |
| Create a stopped managed home without starting | `houmao-mgr project agents create --profile <name>` |
| Fresh-birth launch (`create` + `start`) | `houmao-mgr project agents launch --profile <name>` |
| Rebuild a stopped agent home in place | `houmao-mgr project agents rebuild --agent-id <id> --profile <name>` |
| Start one stopped agent (`stopped -> active`) | `houmao-mgr agents single --agent-id <id> start` |
| Stop one selected agent (`active -> stopped`) | `houmao-mgr agents single --agent-id <id> stop` |
| Restart or recover one active/degraded/stale agent | `houmao-mgr agents single --agent-id <id> restart` |
| Read the current native home | `houmao-mgr agents self home` |
| Check current skill/MCP freshness | `houmao-mgr agents self refresh --check` |
| Refresh native resources without agent restart | `houmao-mgr agents self refresh` |
| Restart the active current managed session | `houmao-mgr agents self restart` |
| Selected-agent gateway operation | `houmao-mgr agents single --agent-id <id> gateway status` |
| Current-session gateway operation | `houmao-mgr agents self gateway status` |
| Selected-agent mail operation | `houmao-mgr agents single --agent-name <name> email read --channel offline --message-ref <ref>` |
| Current-session mail operation | `houmao-mgr agents self email read --channel offline --message-ref <ref>` |
| Selected-agent mailbox binding | `houmao-mgr agents single --agent-name <name> mailbox offline join` |
| Current-session mailbox binding | `houmao-mgr agents self mailbox status` |
| Selected-agent headless turn | `houmao-mgr agents single --agent-id <id> control prompt --text <text>` |
| Current-session headless turn inspection | `houmao-mgr agents self turn status <turn-id>` |
| Remove one stopped session (retire record, preserve memory) | `houmao-mgr agents single --agent-id <id> remove [--dry-run] [--purge]` |
| Force-remove a live or broken active agent and delete its record | `houmao-mgr agents single --agent-id <id> remove --force --purge` |
| Clean session logs or mailbox secrets | `houmao-mgr agents single --agent-id <id> cleanup logs\|mailbox [--dry-run]` |
| Register an external reference | `houmao-mgr agents external register --name <local-name> --api-base-url <url> --agent-ref <remote-ref>` |

Plain and fancy `agents single state` output includes the retained roster mode and default permission setting when the CLI can verify the selected local owner's policy, and reports `terminal_attachment` separately from native readiness for structured TUI backends (`codex_app_server_tui` and `hermes_tui`). Use `agents single ... access list` for retained enrollments, signer identities, and per-principal fallback. To allow a verified principal to read only status, grant `agent agent.status.read` and use `access default-fallback set PRINCIPAL disabled` through the live, retained, or verified passive administration path. Use `access explain` to verify the principal's effective access. `--print-json` returns the operational state payload. [Gateway Authorization Policy](../gateway/operations/authorization-policy.md)

Use `control prompt --text TEXT` on the selected agent. Managed targets require a live gateway. The same-host manager can send immediate input directly to an explicitly bare target. Structured TUI backends (`codex_app_server_tui` and `hermes_tui`) return native control evidence (`evidence_source="tui_native"`) without injecting terminal keystrokes (`send_keys` is unsupported). [Managed Hermes](../run-phase/hermes-modes.md#terminal) · [Codex App-Server Service and TUI](../run-phase/codex-app-server-service.md)

`control prompt` accepts optional `--turn-timeout-seconds` on service, `codex_app_server_tui`, and Web agents and `--inactivity-timeout-seconds` on service, `codex_app_server_tui`, and DSH Web agents, with both budgets unbounded by default. Request validation rejects non-positive, non-finite, or unsupported mode overrides before dispatch, including `--inactivity-timeout-seconds` on Kimi Web and either flag on Hermes TUI, parser-backed TUI, or headless agents.

`control interrupt` pauses all unpaused gateway-owned in-memory reminders by default (`--pause-reminders`) before cancellation settles so overdue repeating reminders do not trigger new work immediately after an explicit stop. Pass `--no-pause-reminders` to keep active reminders armed, or resume paused reminders later through `gateway reminders set` (`PUT /v1/reminders/{reminder_id}`). On connected verified Web hosts (`dsh_web` and `kimi_web`), `control interrupt` remains available even while ordinary prompt admission is `blocked_reconciliation`.

#### Migration Examples

| Old ambiguous path | New maintained path |
|---|---|
| `houmao-mgr agents list` | `houmao-mgr agents global list` |
| `houmao-mgr agents stop --agent-id <id>` | `houmao-mgr agents single --agent-id <id> stop` |
| `houmao-mgr agents prompt --agent-name <name> --prompt <text>` | `houmao-mgr agents single --agent-name <name> control prompt --text <text>` |
| Manual session adoption | Start a new managed agent with `houmao-mgr project agents launch --profile <name>`. See [Upgrading From Manual Session Adoption](../run-phase/session-lifecycle.md#upgrading-from-manual-session-adoption) for existing sessions. |
| `houmao-mgr agents prompt --prompt <text>` from inside the managed session | `houmao-mgr agents self control prompt --text <text>` |
| `houmao-mgr agents interrupt` from inside the managed session | `houmao-mgr agents self control interrupt` |
| `houmao-mgr agents gateway prompt --agent-id <id> --prompt <text>` | `houmao-mgr agents single --agent-id <id> control prompt --text <text>` |
| `houmao-mgr agents gateway prompt --prompt <text>` from inside the managed session | `houmao-mgr agents self control prompt --text <text>` |
| `houmao-mgr agents mail read --channel offline --message-ref <ref>` from inside the managed session | `houmao-mgr agents self email read --channel offline --message-ref <ref>` |
| `houmao-mgr agents launch --launch-profile <name>` | `houmao-mgr project [--project-dir <dir>] agents launch --profile <name>` |
| `houmao-mgr agents external register ...` | unchanged: `houmao-mgr agents external register ...` |

#### Gateway, Mail, Mailbox, Memory, And Turn

New agents use UUIDs by default. `--agent-id` supplies an opaque stable ID; explicit `--agent-id-mode name-hash` selects deterministic name hashing when the caller guarantees name uniqueness. Combining supplied ID and explicit mode fails. `rebuild`, `start`, `restart`, rename, and mail changes preserve the persisted ID. See [Agent Identity](../run-phase/agent-identity.md).

Mail lifecycle operations require `--channel offline|online`. Summary `email status` and `resolve-live` expose both slots. Use `--expected-binding-id` from status or round context to pin an operation; stale targeting fails without retrying another mailbox. Canonical mail identity prefers configured online mail, then offline, and never routes delivery. Offline join/leave uses `mailbox offline status|join|leave` without restarting the body.

Selected agents use `agents single --agent-id ID` or a unique `--agent-name NAME`. The current agent uses `agents self`. Use `control prompt|interrupt` for verbatim control and `work submit` for attributed peer requests. The `gateway` group provides status, send-keys, TUI observation, reminders, and per-channel mail notifier administration.

On a verified keyed gateway, select an enrolled signer before a versioned-file subcommand, as in `houmao-mgr agents single --agent-id "$TARGET_AGENT_ID" files --signer "$SIGNER" mounts`. An explicitly unsigned request uses the target's unsigned admission policy. If the gateway denies the selected caller, use the attempted action, mount, and available reason from stderr. The target owner can use `access list` and `access explain PRINCIPAL RESOURCE ACTION` to inspect the enrollment and effective permission. [Versioned Gateway File Edits](../gateway/operations/versioned-file-edits.md)

Use `email resolve-live` to discover binding IDs and the selected endpoint. Managed agents use their gateway for `email status|list|peek|read|send|post|reply|mark|move|archive`. Bare agents perform one-off operations through their shared adapter. To reconcile an uncertain write, inspect the original mailbox and binding.

Mailbox commands (`register`, `unregister`, and `status`) update or inspect late filesystem mailbox bindings for an existing managed agent. Selected-agent binding uses `agents single --agent-name <name> mailbox ...`; current-session binding uses `agents self mailbox ...`.

Memory commands live under `agents single ... memory ...` and `agents self memory ...`. The memo is a free-form `houmao-memo.md` file; page writes under `pages/` do not edit it. Use the scoped `memory resolve --path <page>` command to return page-relative, memo-relative, absolute, existence, and kind data when an operator or agent wants to author a link manually.

Use `control prompt --text TEXT` for headless submission. Its supported model and reasoning options apply to that turn. Use scoped `turn status|events|stdout|stderr` with the returned turn ID to read saved evidence.

Session removal and registry retirement or purge belong under `agents single ... remove [--dry-run] [--force] [--purge]` (preserving managed memory). Session-scoped maintenance cleanup remains under `agents single ... cleanup logs` and `agents single ... cleanup mailbox`. `agents self` omits `remove` and `cleanup`.

### `mailbox` — Local filesystem mailbox administration

```
houmao-mgr mailbox [OPTIONS] COMMAND [ARGS]...
```

Local operator commands for filesystem mailbox roots and address lifecycle. This surface does not require a running server.

#### Subcommands

| Subcommand | Description |
|---|---|
| `init` | Bootstrap or validate one filesystem mailbox root. |
| `status` | Inspect mailbox-root health plus active, inactive, and stashed registration counts. |
| `register` | Create or reuse one filesystem mailbox registration for a full mailbox address. |
| `unregister` | Deactivate or purge one filesystem mailbox registration. |
| `accounts list|get` | Inspect mailbox registrations as operator-facing mailbox accounts. |
| `messages list|get` | Inspect structural message projections for one registered mailbox address. |
| `repair` | Rebuild one filesystem mailbox root's shared index state locally. |
| `cleanup` | Remove inactive or stashed mailbox registrations while preserving active registrations and canonical `messages/` history. |
| `clear-messages` | Clear delivered message content and derived message state while preserving mailbox registrations. |
| `export` | Export selected mailbox accounts and indexed messages into a portable archive directory. |

`mailbox register` makes an exclusive ownership claim in the selected registry's configured store. A same-owner retry is idempotent; an occupied address owned by another agent conflicts. Force, stash, overwrite prompts, and `--yes` cannot replace its owner. Release the old registration explicitly before a new owner joins; retained history remains private to the old registration.

`mailbox messages list|get` is structural inspection over canonical message metadata plus address-scoped projection metadata. Participant-local mutable state such as `read`, `starred`, `archived`, and `deleted` belongs on actor-scoped `houmao-mgr agents single ... email ...` or `houmao-mgr agents self email ...` workflows rather than this operator/admin surface.

`mailbox clear-messages` is the destructive whole-root message reset. It clears delivered filesystem mail, message projections, mailbox-local message/thread state, and mailbox-owned managed-copy attachments while preserving mailbox registrations and account directories. Use `--dry-run` to preview and `--yes` for non-interactive confirmation; external `path_ref` attachment targets are not deleted.

`mailbox export` is the maintained archive path for filesystem mailbox roots. It requires `--output-dir <dir>` plus an explicit account scope: either `--all-accounts` or one or more `--address <full-address>` values. The output directory must not already exist. The default `--symlink-mode materialize` writes regular files and directories, including materialized projection links and symlink-backed private account directories, and verifies the archive contains no symlinks. Use `--symlink-mode preserve` only when you explicitly want archive-internal relative projection symlinks and the target filesystem supports symlink creation. The archive root contains `manifest.json`, canonical messages under `messages/`, selected account metadata and mailbox-local state under `accounts/`, and copied mailbox-owned managed-copy attachments under `attachments/managed/`; external `path_ref` targets are recorded in the manifest instead of copied. Prefer this command over raw recursive mailbox-root copying when preparing an archive.

Direct brain-build and direct native-agent credential CRUD are internal native-agent plumbing. The maintained direct paths are documented under [`internals`](internals.md):

```text
houmao-mgr internals native-agent brain build --native-agent-root <path> ...
houmao-mgr internals native-agent credentials <tool> <verb> --native-agent-root <path> ...
```

Ordinary project users manage credentials through `houmao-mgr project [--project-dir <dir>] credentials <tool> ...` and launch through `houmao-mgr project agents launch`.

### `system-skills` — Actor-pack lifecycle for resolved tool homes

```
houmao-mgr system-skills [OPTIONS] COMMAND [ARGS]...
```

Install, diagnose, inspect, upgrade, or remove complete Houmao actor packs for resolved Claude, Codex, Kimi Code, or Copilot homes, or for the cross-client `universal` Agent Skills target.

#### Subcommands

| Subcommand | Description |
|---|---|
| `list` | Show actor packs, six standalone roots, default lanes, shared ownership, activation posture, and the parent-scoped child inventory. |
| `install` | Transactionally install the external default or repeatable `--pack admin|agent` selections. |
| `status` | Report config integrity, per-pack state, drift, conflicts, and legacy flat evidence. |
| `doctor` | Read installed tree and release evidence for an expected pack in an explicit or managed-agent home. |
| `upgrade` | Refresh selected packs and remove only legacy flat paths with package-linked or known-content evidence. |
| `uninstall` | Remove selected config-owned packs, or all owned packs when `--pack` is omitted. |

Operational notes:

- `system-skills install` requires `--tool`; the value may be one supported target or a comma-separated list such as `claude,codex,kimi,copilot,universal`
- mutating lifecycle commands also require `--tool` and accept the same single-tool or comma-separated tool syntax
- `--home` is valid only when `--tool` names one tool; comma-separated multi-tool operations resolve each home independently
- `system-skills status` requires `--tool` and accepts optional `--home`
- `system-skills doctor` accepts either `--tool` with optional `--home`, or exactly one managed selector `--agent-id` or `--agent-name`; omitted `--pack` expects `agent`
- when `--home` is omitted, tool-specific targets resolve with precedence tool-native home env var (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `KIMI_CODE_HOME`, `COPILOT_HOME`), then the project-scoped default home; `universal` resolves to `~/.agents`
- the project-scoped defaults are `<cwd>/.claude` for Claude, `<cwd>/.codex` for Codex, `<cwd>/.kimi-code` for Kimi, and `<cwd>/.github` for Copilot
- `kimi` means Kimi Code CLI, not legacy MoonshotAI `kimi-cli`, which upstream says is being wound down in favor of Kimi Code CLI
- `universal --home <path>` treats `<path>` as the `.agents` root that contains `skills/`; omitted-home universal installs land under `~/.agents/skills/`
- omitting `--pack` on `install` or `upgrade` selects the external `admin` default. Managed launches default to `agent`.
- repeatable `--pack` accepts only complete static packs, `admin` or `agent`; standalone names and parent-scoped child ids are not pack selectors
- old `--skill`, `--set`, and `--skill-set` selectors fail with a migration diagnostic
- copy projection is the default; optional `--symlink` links each top-level destination directly to its complete packaged source
- the `admin` pack projects welcome, admin entrypoint, shared routines, and both top-level loops; the `agent` pack projects agent entrypoint, shared routines, and both loops
- Kimi output reports a discovery caveat because `--home` places files; Kimi Code discovers them when a later launch uses the same `KIMI_CODE_HOME`, passes the path with `--skills-dir`, or includes it through `extra_skill_dirs`
- the lifecycle config records the Houmao release and collection projection mode plus one name, destination, complete-tree digest, and non-empty pack-owner set per standalone skill; unrelated and untracked paths remain outside Houmao ownership
- `status` classifies each pack as absent, complete, incomplete, drifted, or conflicting without mutating the home
- `upgrade` preserves modified, unknown, and partial legacy flat projections for operator review; `uninstall` removes only selected config-owned paths and preserves ownership conflicts
- managed brain build, `create`, `launch`, and `rebuild` use exact copy-based agent-pack synchronization; stored source/profile policy may override or disable that managed default

For the detailed catalog, projection, and ownership contract, see [system-skills](system-skills.md).

Startup note:

- `houmao-mgr` builds one root Click command tree at process startup, so a stale import in any registered command group can block `houmao-mgr --version`, root help, and unrelated subcommands before dispatch

### `project` — Repo-local Houmao project overlays

```
houmao-mgr project [OPTIONS] COMMAND [ARGS]...
```

Local operator workflow for bootstrapping, inspecting, authoring, and launching from one Houmao project. By default project commands discover the nearest initialized `.houmao/` overlay from the current working directory. Use `houmao-mgr project --project-dir <dir> ...` to select a human-facing project directory explicitly; the selected overlay root is `<dir>/.houmao`.

Group options:

| Option | Description |
|---|---|
| `--project-dir DIRECTORY` | Human-facing project directory. Resolves the project overlay as `<project-dir>/.houmao` and applies to every nested project subcommand. |

Command shape:

```text
houmao-mgr project
├── init | status | migrate
├── skills
│   ├── add | set | list | get | remove
├── credentials <tool>
│   ├── list | get | add | set | login | rename | remove
├── specialist
│   ├── create | set | list | get | remove
├── profile
│   ├── create | set | list | get | remove
├── agents
│   ├── create | launch | rebuild | stop | list | get
└── mailbox
    ├── init | status | register | unregister | repair | cleanup
    ├── accounts list|get
    └── messages list|get
```

#### Subcommands

| Subcommand | Description |
|---|---|
| `init` | Create or validate the selected overlay root, default `<pwd>/.houmao`, write `houmao-config.toml`, write `.gitignore`, create `catalog.sqlite`, and create managed `content/` roots. |
| `status` | Report whether a project overlay was discovered under the selected overlay root, which catalog was found, and which agent-definition root is effective. |
| `migrate` | Inspect or apply one supported project-structure migration into the current overlay layout. |
| `skills` | Maintain canonical project-local custom skills under `.houmao/content/skills/`. |
| `specialist` | Higher-level specialist workflow persisted in `.houmao/catalog.sqlite` with file-backed payloads under `.houmao/content/`. |
| `profile` | Specialist-backed reusable project profiles. |
| `agents` | Create, launch, rebuild, inspect, and stop project-managed agents from specialists or profiles. |
| `mailbox` | Project-scoped wrapper over the generic mailbox-root CLI targeting `mailbox/` under the active overlay root. |

Project overlay notes:

- `project init` bootstraps `<pwd>/.houmao` by default.
- `project --project-dir /repo init` bootstraps `/repo/.houmao` even when invoked from another directory.
- `project --project-dir /repo status` reports `/repo/.houmao` with `overlay_root_source: project_dir` and does not use cwd discovery.
- `HOUMAO_PROJECT_OVERLAY_DIR=/abs/path` selects `/abs/path` as the overlay root directly and must be absolute.
- `HOUMAO_PROJECT_OVERLAY_DISCOVERY_MODE=ancestor` is the default ambient lookup mode; `cwd_only` restricts ambient lookup to `<pwd>/.houmao/houmao-config.toml`.
- The selected overlay root gets a local `.gitignore` containing `*`, so the whole overlay stays local-only without editing the repo root `.gitignore`.
- Without `--project-dir`, `project status` resolves the active overlay root from `HOUMAO_PROJECT_OVERLAY_DIR` first, then ambient discovery under `HOUMAO_PROJECT_OVERLAY_DISCOVERY_MODE`, and reports the effective discovery mode in its JSON payload.
- `project status` also reports a `migration` payload when an overlay is present so operators can tell whether legacy structure still needs explicit conversion.
- `project init` creates `catalog.sqlite` plus managed `content/prompts/`, `content/auth/`, `content/skills/`, and `content/setups/` under the selected overlay root.
- `project init` does not create `agents/`, `mailbox/`, or `easy/` under the selected overlay root by default.
- `project skills add|set|list|get|remove` is the maintained project-local custom-skill registry. Canonical custom-skill storage lives under `.houmao/content/skills/`; `.houmao/agents/skills/` is derived projection only. Operator-provided source directories are treated as read-only inputs.
- `project migrate` is the explicit upgrade path for supported older overlay layouts. Ordinary project commands do not silently migrate known legacy specialist metadata or compatibility-tree-first project skills in place.

#### `project skills`

`project skills` manages the canonical project-local skill registry rooted at `.houmao/content/skills/`.

| Subcommand | Description |
|---|---|
| `add` | Register one new project skill from a source directory. |
| `set` | Replace the source binding and storage mode for an existing project skill. |
| `list` | List registered project skills. |
| `get` | Inspect one registered project skill, including canonical and derived projection paths. |
| `remove` | Remove one unreferenced project skill registration. |

`project skills` notes:

- `add` and `set` require `--name` plus `--source <dir>` pointing at a skill directory containing `SKILL.md`. Houmao reads from that source directory but must not delete, move, or rewrite it.
- `--mode copy|symlink` controls the canonical project binding. `copy` is the default and snapshots the source tree into `.houmao/content/skills/<name>`. `symlink` makes `.houmao/content/skills/<name>` a symlink to the source directory.
- Successful `add|set|remove` rematerializes `.houmao/agents/skills/<name>` as derived symlinks from the canonical project registry. Operators should treat `.houmao/agents/skills/` as compatibility projection only, not as hand-edited project state.
- `remove` fails clearly while any specialist still references the target skill name.

#### `project migrate`

`project migrate` is the only supported writer for legacy-to-current project-structure upgrades.

| Option | Description |
|---|---|
| _none_ | Show the detected migration plan without mutating the overlay. |
| `--apply` | Apply the supported migration plan in place. |

`project migrate` notes:

- The command targets the active overlay selected through `HOUMAO_PROJECT_OVERLAY_DIR` or ambient discovery.
- Successful apply rewrites supported legacy project structure into the current catalog-backed layout and removes the replaced legacy files after import.
- Ordinary `project`, `project`, and catalog-backed workflows do not silently upgrade known legacy easy-specialist metadata or compatibility-tree-first project skills in place.
- Unsupported legacy layouts fail with explicit guidance instead of partial mutation.

#### `project agents`

`project agents` launches and controls project agents. It also exposes low-level maintenance commands for the compatibility projection tree under `agents/` in the active overlay root.

| Subcommand | Description |
|---|---|
| `presets list|get|add|set|remove` | Manage named recipe files under `agents/presets/<name>.yaml`. The native command family is `internals native-agent recipes`. |
| `launch-profiles list|get|add|set|remove` | Manage explicit recipe-backed reusable birth-time launch profiles projected under `agents/launch-profiles/<name>.yaml`. See the dedicated section below for the field set. |
| `tools <tool> get` | Inspect one tool subtree, including adapter, setup, and auth bundle summaries. Supported tool families are `claude`, `codex`, `kimi`, and `dsh`. |
| `tools <tool> setups list|get|add|remove` | Inspect or clone setup bundles under `agents/tools/<tool>/setups/`. |

Low-level boundary notes:

- Use `internals native-agent roles` to manage role prompts. `internals native-agent recipes` and `project agents presets` manage recipe fields such as role, tool, skills, prompt mode, credentials, and tool parameters.
- `launch-profiles ...` owns reusable recipe-backed birth-time launch configuration, including managed-agent identity defaults, working directory, auth override by display name, prompt-mode override, durable env records, declarative mailbox config, launch posture, an optional prompt overlay, an optional gateway mail-notifier appendix default, and an optional memo seed. The stored auth relationship resolves through auth-profile identity, so later auth rename does not break existing launch profiles. For the shared semantic model that ties these to project profiles, see [Launch Profiles](../../getting-started/launch-profiles.md).
- Managed launches prepend a short Houmao-owned prompt header by default. `houmao-mgr` is the canonical direct Houmao interface named by that header, and the stored launch-profile policy plus launch-time flags determine whether the header is enabled for a given launch. See [Managed Launch Prompt Header](../run-phase/managed-prompt-header.md) for what the header contains and the prompt composition order.
- Credential CRUD is no longer part of `internals native-agent tools <tool> ...`. Use `project [--project-dir <dir>] credentials <tool> ...` for project-backed credentials, and `internals native-agent credentials <tool> ... --native-agent-root <dir>` for direct native-agent credentials. `internals native-agent tools <tool> get` and `tools <tool> setups ...` remain focused on tool subtree inspection and setup bundle maintenance.

`internals native-agent recipes` notes:

- `recipes add` requires `--name`, `--role`, `--tool`, accepts repeatable `--skill`, optional `--auth`, optional `--setup` (defaults to `default`), and optional `--prompt-mode` (`unattended` or `as_is`; defaults to `unattended` when omitted).
- `recipes set` patches without dropping advanced blocks. It supports `--role`, `--tool`, `--setup`, `--auth`, `--clear-auth`, repeatable `--add-skill` and `--remove-skill`, `--clear-skills`, `--prompt-mode`, and `--clear-prompt-mode`. `mailbox` and `extra` blocks already present in a recipe are preserved.
- The system rejects creation or mutation that would make two recipes share the same `(role, tool, setup)` tuple.
- `recipes remove` deletes the named recipe file but does not delete any launch profile that references it; remove referencing launch profiles separately when needed.

`internals native-agent launch-dossiers` notes:

- `launch-profiles add` requires `--name` and `--recipe`. It accepts: `--agent-name`, `--agent-id`, `--workdir`, `--auth`, `--prompt-mode {unattended|as_is}`, repeatable `--env-set NAME=value`, managed system-skill flags (`--system-skill-pack admin|agent`, `--system-skills-mode {inherit|extend|replace|none}`, `--no-system-skills`), mailbox flags (`--mail-transport {filesystem|stalwart}`, `--mail-principal-id`, `--mail-address`, `--mail-root`, `--mail-base-url`, `--mail-jmap-url`, `--mail-management-url`), launch posture flags (`--mode {headless|service|tui|web}`, `--no-gateway`, `--gateway-port`), restart chat-session flags (`--relaunch-chat-session-mode {new|tool_last_or_new|exact}`, `--relaunch-chat-session-id`), prompt-overlay flags (`--prompt-overlay-mode {append|replace}`, `--prompt-overlay-text`, `--prompt-overlay-file`), `--gateway-mail-notifier-appendix-text`, and memo-seed flags (`--memo-seed-text`, `--memo-seed-file`, `--memo-seed-dir`).
- `launch-profiles add` rejects an existing profile name by default. Passing `--yes` confirms same-lane replacement of an existing explicit launch profile; replacement uses create semantics, so omitted optional fields are cleared instead of preserved. `--yes` does not allow replacing an project profile with an explicit launch profile.
- `launch-profiles add` also accepts `--managed-header` or `--no-managed-header` to store explicit managed-header whole-header policy, plus repeatable `--managed-header-section SECTION=enabled|disabled` to store section policy. Omitting whole-header flags stores `inherit`; omitting section flags stores no section entries. For the conceptual model behind these flags, see [Managed Launch Prompt Header](../run-phase/managed-prompt-header.md).
- `launch-profiles set` patches without dropping unspecified advanced blocks and exposes matching `--clear-*` flags for nullable fields (`--clear-agent-name`, `--clear-agent-id`, `--clear-workdir`, `--clear-auth`, `--clear-prompt-mode`, `--clear-env`, `--clear-system-skills`, `--clear-mailbox`, `--clear-mode`, `--clear-relaunch-chat-session`, `--clear-managed-header`, `--clear-managed-header-section`, `--clear-managed-header-sections`, `--clear-prompt-overlay`, `--clear-gateway-mail-notifier-appendix`, `--clear-memo-seed`).
- Managed system-skill pack selectors without `--system-skills-mode` infer `extend`. Profile mode `inherit` uses the source recipe's effective selection, `extend` adds packs to that source selection, `replace` uses exactly the selected packs, and `none` installs no Houmao system-skill packs for future launches.
- Supplying `--gateway-mail-notifier-appendix-text` on `launch-profiles add|set` stores a default appended to future runtime notifier prompts. Launching from the profile seeds that text into gateway notifier state without enabling notifier polling. Later live `agents single ... gateway mail-notifier enable --channel <offline|online> --appendix-text ...` or `agents self gateway mail-notifier enable --channel <offline|online> --appendix-text ...` edits runtime state only and do not rewrite the stored profile.
- Stored restart chat-session policy applies to subsequent `agents single ... start`, `agents single ... restart`, and `agents self restart` operations; it does not apply to first launch or the initial `start` of a freshly `create`d agent unless `--chat-session-mode` is passed explicitly. `--relaunch-chat-session-mode exact` requires `--relaunch-chat-session-id`; IDs are omitted for `new` and `tool_last_or_new`.
- Supplying a new `--memo-seed-text`, `--memo-seed-file`, or `--memo-seed-dir` source on `launch-profiles set` replaces the stored seed. `--clear-memo-seed` cannot be combined with a new memo seed source.
- Memo seeds always replace only the managed-memory components represented by the seed source. `--memo-seed-text` and `--memo-seed-file` touch only `houmao-memo.md`; `--memo-seed-dir` touches `houmao-memo.md` only when that file is present and touches pages only when `pages/` is present. `--memo-seed-text ''` stores an intentional empty memo seed without clearing pages. `--clear-memo-seed` removes stored seed configuration instead of writing an empty memo.
- `launch-profiles set` also accepts `--managed-header` or `--no-managed-header` and repeatable `--managed-header-section SECTION=enabled|disabled`. Whole-header flags are mutually exclusive, `--clear-managed-header` returns the stored whole-header field to `inherit`, `--clear-managed-header-section SECTION` removes one stored section entry, and `--clear-managed-header-sections` removes all stored section entries.
- `project agents launch-profiles add|set` accepts the [tmux server profile options](#tmux-server-profile-options).
- `launch-profiles list` accepts optional `--recipe` and `--tool` filters when those identities are derivable from the referenced recipe.
- `launch-profiles remove` deletes one launch-profile resource without deleting the referenced recipe.
- Launch profiles authored here are recipe-backed and explicit. They are stored as the same kind of catalog object that backs easy `project profile ...`, but the explicit lane keeps the lower-level launch contract visible by intent.

`project credentials claude add|set` notes:

- Claude supports maintained auth inputs `--api-key`, `--auth-token`, `--oauth-token`, optional `--config-dir`, optional `--base-url`, and optional model-selection env values.
- `--config-dir` imports Claude vendor login state from a maintained Claude config root by copying `.credentials.json` and companion `.claude.json` when present.
- `--state-template-file` remains optional Claude bootstrap state only and is not a credential-providing method.
- See [Claude Vendor Login Files](../claude-vendor-login-files.md) for the file-handling rules and the local smoke-validation workflow.

`project credentials kimi add|set` notes:

- Kimi credential CRUD supports `list`, `get`, `add`, `set`, `rename`, and `remove`. Kimi does not have a maintained Houmao credential `login` helper; use explicit `add` or `set` inputs instead.
- Supply native provider and model definitions with `--config-toml <path>`, or put secret-free definitions in the selected tool setup. For a provider that declares `api_key_env = "KIMI_MODEL_API_KEY"`, use `--api-key` to store the referenced value privately.
- OAuth-backed Kimi Code material can be imported with `--code-home <dir>` or with direct file inputs `--config-toml <path>` and optional `--credential-json <path>`. `--code-home` cannot be combined with `--config-toml` or `--credential-json`.
- `set` accepts `--clear-api-key`, `--clear-config-toml`, and `--clear-credential-json`. To replace an env-model bundle, add a credential with native TOML and select its name in the specialist or launch profile.

For example, a local OpenAI-compatible provider with two native effort labels can use this Kimi config. Replace the model ID and effort labels with those supported by your endpoint.

```toml
default_model = "local"

[providers.local]
type = "openai"
base_url = "http://127.0.0.1:9999/v1"
api_key_env = "KIMI_MODEL_API_KEY"

[models.local]
provider = "local"
model = "local-model"
max_context_size = 4096
capabilities = ["thinking", "tool_use"]
support_efforts = ["brief", "deliberate"]
```

```bash
houmao-mgr project credentials kimi add --name local-api \
  --config-toml /path/to/config.toml --api-key "$KIMI_PROVIDER_KEY"
```

Select the `local-api` credential and model alias `local` in the launch profile. Reasoning level `2` selects `deliberate`.

DSH credential bundles store endpoint and API-key environment names in `credential-roles.yaml` beside private `vars.env`. Use `project credentials dsh add|set --adapter deepseek|pi-ai` to supply `--base-url` and, for authenticated routes, `--api-key`. The `--base-url-env` and `--api-key-env` flags bind custom names that must match the provider references in `tool_params`.

When name flags are omitted, `set` uses the bundle's recorded names. Use `--clear-api-key` or `--clear-base-url` to remove a role and its value. `credentials dsh get` shows role names and redacts the API-key value, including keys bound to custom names. [DSH Headless](../run-phase/dsh-headless.md)

#### `project`

`project` is the higher-level project authoring and runtime-instance path.

| Subcommand | Description |
|---|---|
| `specialist create` | Persist one specialist in `catalog.sqlite`, snapshot prompt/auth/skill payloads into `content/`, and materialize the needed `agents/` compatibility projection under the active overlay root. |
| `specialist set` | Patch one existing specialist without recreating it. Preserves unspecified prompt, skill, setup, credential, launch-model, prompt-mode, and env fields, then rematerializes the compatibility projection. |
| `specialist list|get|remove` | Inspect or remove persisted specialist definitions without forcing manual tree inspection; `get` reports stored launch config such as `launch.prompt_mode` and `launch.env_records`. |
| `profile create` | Persist one specialist-backed project profile that captures reusable birth-time launch defaults over exactly one specialist. Stored in the shared launch-profile catalog family with `profile_lane=easy_profile`. |
| `profile list|get|set|remove` | Inspect, patch, or remove persisted project profiles. `get` reports the source specialist plus the stored project-profile launch defaults. `set` patches stored defaults without dropping unspecified fields. `remove` deletes the project profile without removing the specialist it referenced. |
| `agents create` | Materialize a `stopped` (`stop_reason = "created"`) managed home, memo seed, session manifest (`has_started = false`, `native_surface = null`), and non-live gateway `desired-config.json` from `--profile` or `--specialist` without starting live processes. Rejects `--env-set` and existing owners. |
| `agents launch` | Fresh-birth launch (`create` followed by `start`) for a new managed agent from either a compiled specialist (`--specialist`) or a stored project profile (`--profile`). The two selectors are mutually exclusive and exactly one is required. Fails cleanly if an existing `active` or `stopped` agent already owns the resolved `agent_id`. |
| `agents rebuild` | Re-project Houmao-managed home files from `--profile` or `--specialist` onto one compatible `stopped` agent's preserved home (`--agent-id <id>`, same runtime root and tool family), keeping `agent_id`, provider-local history, memory, and session/gateway continuity while remaining `stopped` (`stop_reason = "rebuilt"`). Rejects `--env-set`, `active`/`retired` targets, and `gateway_mode` changes. |
| `agents stop` | Stop one managed agent through the project-aware easy instance surface. |
| `agents list|get` | View existing managed-agent runtime state as project-local specialist instances. `list` and `get` also report the originating project-profile identity when runtime-backed state makes it resolvable. |

`project specialist create` notes:

- `--name` and `--tool` are required.
- `--credential` is optional; when omitted, Houmao uses `<specialist-name>-creds` as the auth display name.
- `--system-prompt` and `--system-prompt-file` are both optional; provide at most one.
- `--no-unattended` opts out of the easy unattended default and persists `launch.prompt_mode: as_is` for that specialist.
- For Kimi specialists, the default `launch.prompt_mode: unattended` is the supported managed no-question control for visible TUI launches as well as headless launches. Use `--no-unattended` only to preserve provider approval behavior, not to switch between TUI and headless posture.
- repeatable `--env-set NAME=value` stores durable specialist-owned launch env under `launch.env_records`.
- `--model` and `--reasoning-level` are the supported launch-owned model-selection surfaces. `--reasoning-level` is a tool/model-specific preset index rather than a portable `1..10` knob.
- repeatable `--system-skill-pack admin|agent` stores specialist-owned managed system-skill policy under `launch.system_skills`; selectors without `--system-skills-mode` infer `extend`, `--system-skills-mode replace` stores exact selection, and `--no-system-skills` stores disabled policy. Omitted policy keeps the managed `agent`-pack default.
- repeatable `--skill <name>` binds already registered project skills by name.
- repeatable `--with-skill <dir>` is a convenience path that registers or updates one canonical project skill entry and then binds it to the specialist. Houmao treats the provided source directory as read-only input.
- when the selected specialist name already exists, `specialist create` prompts before replacing the specialist-owned prompt and recipe projection and accepts `--yes` for non-interactive replacement.
- If neither system-prompt option is supplied, the compiled role remains valid and the runtime treats it as having no startup prompt content.
- specialist `--env-set` is separate from credential env and rejects auth-owned or Houmao-owned reserved env names.
- Claude credential lanes use the same credential semantics in both `project credentials claude add|set` and `project specialist create --tool claude`, but the flag names differ: the dedicated credential surface uses unprefixed names (`--api-key`, `--auth-token`, `--oauth-token`, `--config-dir`, `--base-url`) while the easy-specialist surface uses prefixed names (`--api-key`, `--claude-auth-token`, `--claude-oauth-token`, `--claude-config-dir`, `--base-url`). Model selection on the easy surface is now unified under `--model` plus optional `--reasoning-level`, with `--claude-model` retained only as a compatibility alias for `--model`.
- Claude auth bundle updates are patch-preserving: setting `--claude-oauth-token`, `--claude-config-dir`, or `--base-url` does not implicitly delete other stored Claude auth inputs, and refreshing `--claude-config-dir` replaces the imported vendor login files as one maintained set. `--claude-model` no longer writes auth-owned model env; it resolves into launch-owned model selection.
- `--claude-state-template-file` remains optional Claude bootstrap state and is not itself a credential-providing method on the easy-specialist surface.
- The maintained vendor-login lane is still directory-based. Pass `--config-dir` or `--claude-config-dir`, not separate `.credentials.json` or `.claude.json` file flags.
- Detailed vendor-native model tuning belongs in the relevant specialist or credential skill documentation rather than the core CLI reference.
- `project specialist create --tool kimi` accepts `--kimi-code-home`, `--kimi-config-toml`, and `--kimi-credential-json`. Set the endpoint and provider type in native TOML. Use `--api-key` for a matching private key reference and `--model` to select a configured alias.
- The project-local catalog is the source of truth; `agents/` under the active overlay root is a compatibility projection that is materialized as needed.

`project specialist set` notes:

- `--name` is required and must identify an existing specialist. At least one update or clear flag is required.
- Patchable fields include prompt (`--system-prompt`, `--system-prompt-file`, `--clear-system-prompt`), skills (`--with-skill`, `--add-skill`, `--remove-skill`, `--clear-skills`), setup (`--setup`), credential (`--credential`), prompt mode (`--prompt-mode`, `--clear-prompt-mode`), launch-owned model (`--model`, `--clear-model`, `--reasoning-level`, `--clear-reasoning-level`), persistent env (`--env-set`, `--clear-env`), and managed system-skill policy (`--system-skill-pack`, `--system-skills-mode`, `--no-system-skills`, `--clear-system-skills`).
- `--env-set` replaces the stored specialist env mapping with the repeated `NAME=value` records supplied on that command. Use `--clear-env` to remove the mapping.
- `--with-skill <dir>` registers or updates one canonical project skill entry and then adds that skill to the specialist without mutating the provided source directory. `--add-skill <name>` adds an already registered project skill by name. `--remove-skill <name>` removes that skill from the specialist definition; shared project skill content is not deleted just because one specialist stops referencing it.
- `--setup <name>` switches to another setup bundle for the specialist's current tool lane. When the preset name changes, the old specialist-owned projected preset file is removed after the catalog projection is materialized.
- `--credential <name>` selects an existing credential display name for the specialist's current tool lane. It does not create or mutate credential bundles.
- `specialist set` does not rename specialists and does not change the tool lane; create a new specialist when either identity should change.
- Updates affect future launches and profile resolutions. Already-running easy instances are not mutated in place.

`project profile create` notes:

- `--name` and `--specialist` are required. The named profile targets exactly one existing specialist.
- Optional birth-time defaults: `--agent-name`, `--agent-id`, `--workdir`, `--auth`, `--prompt-mode {unattended|as_is}`, `--model`, `--reasoning-level`, repeatable `--env-set NAME=value`, managed system-skill flags (`--system-skill-pack admin|agent`, `--system-skills-mode {inherit|extend|replace|none}`, `--no-system-skills`), mailbox flags (`--mail-transport {filesystem|stalwart}`, `--mail-principal-id`, `--mail-address`, `--mail-root`, `--mail-base-url`, `--mail-jmap-url`, `--mail-management-url`), launch posture flags (`--mode {headless|service|tui|web}`, `--no-gateway`, `--gateway-port`), restart chat-session flags (`--relaunch-chat-session-mode {new|tool_last_or_new|exact}`, `--relaunch-chat-session-id`), managed-header flags (`--managed-header`, `--no-managed-header`, repeatable `--managed-header-section SECTION=enabled|disabled`), prompt-overlay flags (`--prompt-overlay-mode {append|replace}`, `--prompt-overlay-text`, `--prompt-overlay-file`), `--gateway-mail-notifier-appendix-text`, and memo-seed flags (`--memo-seed-text`, `--memo-seed-file`, `--memo-seed-dir`).
- Across tools and run modes, `--prompt-mode unattended` requires the most permissive supported native posture with routine approvals disabled. A conflicting permission setting fails launch before the agent starts. Use `--prompt-mode as_is` for custom restrictions or native approvals. Kimi unattended launches use native `auto`. [Launch Policy](../build-phase/launch-policy.md)
- `project profile create` rejects an existing profile name by default. Passing `--yes` confirms same-lane replacement of an existing project profile; replacement uses create semantics, so omitted optional fields are cleared instead of preserved. `--yes` does not allow replacing an explicit launch profile with an project profile.
- `project profile set --name <profile>` patches stored defaults on an existing project profile while preserving unspecified fields. Clear flags include `--clear-agent-name`, `--clear-agent-id`, `--clear-workdir`, `--clear-auth`, `--clear-prompt-mode`, `--clear-env`, `--clear-system-skills`, `--clear-mailbox`, `--clear-mode`, `--clear-relaunch-chat-session`, `--clear-managed-header`, `--clear-managed-header-section`, `--clear-managed-header-sections`, `--clear-prompt-overlay`, `--clear-gateway-mail-notifier-appendix`, and `--clear-memo-seed`.
- Use `project profile create` or `set` to store a live headless pane style and detail level. [Headless Display Options](#headless-display-options)
- `project profile create|set` accepts the [tmux server profile options](#tmux-server-profile-options).
- Easy-profile managed system-skill policy follows the shared launch-profile rules: omitted means inherit from the specialist/recipe source, pack selectors without mode infer `extend`, `replace` stores exact pack selection, and `none` disables Houmao system-skill packs for future launches.
- Project profiles support the same stored notifier appendix default as native launch dossiers through `--gateway-mail-notifier-appendix-text`; launches seed it into runtime gateway notifier state without enabling polling.
- Easy-profile memo seed semantics match native launch dossiers: stored seeds replace only represented memo/pages components, and `--clear-memo-seed` removes stored seed configuration rather than seeding an empty memo.
- The persisted project profile lives in the shared catalog launch-profile family with `profile_lane=easy_profile` and `source_kind=specialist`. It projects into the same compatibility tree (`.houmao/agents/launch-profiles/<name>.yaml`) used by native launch dossiers.
- `--auth <name>` is display-name-oriented at the CLI, but the stored project-profile relationship resolves through auth-profile identity so later `project credentials <tool> rename` continues to work.
- Omitting both managed-header flags on `project profile create` stores `inherit`, which falls back to the default enabled managed-header behavior later at launch time.
- When no active project overlay exists for the caller, `project profile create` ensures `<cwd>/.houmao` exists before persisting the profile (matching the `project specialist create` bootstrap behavior).
- `project profile remove` removes only the profile definition. It does not remove the specialist that the profile referenced.
- For the conceptual model that ties project profiles to native launch dossiers, see [Launch Profiles](../../getting-started/launch-profiles.md).

##### Tmux Server Profile Options

| Option | Effect |
| --- | --- |
| `--tmux-server {user-default\|houmao-default\|new\|socket}` | Store the server mode for future tmux-backed births. |
| `--tmux-socket-path <absolute-path>` | Supply the address of the running server when the mode is `socket`. |
| `--clear-tmux-server` | Remove the stored selector on `set`. Supply this flag on its own for the tmux selector. |

Both project profile authoring lanes validate and save the selector without contacting tmux. The matching `get` command reports it under `defaults.posture.tmux`. Omit all three options on `set` to keep the prior selector. Setting a mode replaces the whole selector, including any saved socket path.

`project agents create`, `project agents launch`, and `project agents rebuild` notes:

- `project agents create` accepts `--profile` or `--specialist` (mutually exclusive) plus birth-time, gateway, mailbox, mode, tmux, and `--executor` options; rejects `--env-set` (one-off live-generation env cannot persist into durable startup inputs) and existing owners; writes `session_manifest.json` (`has_started = false`, `native_surface = null`), `gateway_manifest.json`, `gateway/desired-config.json`, optional mail-notifier appendix, and a `stopped` (`relaunchable = true`, `stop_reason = "created"`) registry record with zero live processes spawned and no interactive tmux attach.
- `project agents rebuild --agent-id <id>` accepts `--profile` or `--specialist` plus birth-time and gateway overrides (including tri-state `--gateway-background / --no-gateway-background` so omitted flags preserve saved gateway execution mode, and `--no-gateway` to confirm bare mode); rejects `--env-set`, `active`/`retired` targets, runtime-root or tool-family mismatches, and `gateway_mode` changes (`managed` <-> `bare`); re-projects Houmao-managed home files onto the preserved home while keeping `agent_id`, provider-local history, memory, `session_root`, `queue.sqlite`, and gateway access continuity; merges explicitly supplied gateway overrides into `desired-config.json`; and leaves the agent `stopped` (`stop_reason = "rebuilt"`) with no interactive tmux attach.
- `project agents launch` performs fresh birth only (`create` followed by `start`) and fails cleanly if an existing `active` or `stopped` agent already owns the resolved `agent_id`. To update a preserved home, stop the agent (if active), run `project agents rebuild --agent-id <id>`, and run `agents single --agent-id <id> start`. For a clean replacement, run `agents single --agent-id <id> remove --force --purge` before launching.
- `--tmux-server` replaces the profile's `defaults.posture.tmux` for one birth. With both omitted, the command uses its admitted executor socket or explicit local scope, then the enclosing tmux server, then the account's native default. `--session-name` names a session on the selected server. Later `start` and `restart` operations use the socket saved at birth.
- `project agents launch --profile review --tmux-server socket --tmux-socket-path /run/user/1000/review.sock` requires that server to be running in the execution owner's context. A missing server or a choice that conflicts with the executor's bound socket fails cleanly. Use `--tmux-server houmao-default` to allow startup on the shared Houmao socket.
- `--mode {headless|service|tui|web}` overrides `defaults.posture.mode` for this birth. With both omitted, Claude, Codex, and Kimi select `tui`, DSH selects `web`, and Hermes selects `service`. `project profile set --clear-mode` removes a stored default. Configure `unattended` or `as_is` separately through the prompt policy.
- Codex `tui` defaults to the structured app-server backend (`codex_app_server_tui`), which requires Codex `>=0.170.0`, owns a private `codex app-server` listener, and attaches the stock Codex TUI in tmux to the same thread. Ordinary CLI workflows do not expose legacy parser-backed Codex TUI tracking (`local_interactive`). Setting `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` (`1`, `true`, `yes`, or `on`) enables a temporary legacy fallback that emits a deprecation and retirement warning. Pre-existing persisted legacy Codex `local_interactive` agents continue to allow read-only `state` inspection, `project agents get`, and `stop` without setting `HOUMAO_CODEX_LEGACY_TUI_TRACKING` (while surfacing the retirement warning), whereas `start` and `restart` reject them unless `HOUMAO_CODEX_LEGACY_TUI_TRACKING` is enabled and direct operators to launch fresh on `codex_app_server_tui`.
- The selected execution owner checks the supported tool and mode before starting a provider. See [Session Lifecycle](../run-phase/session-lifecycle.md) for the mode matrix, handoff, and runtime schema boundary.
- Exactly one of `--specialist` or `--profile` is required. The two selectors are mutually exclusive.
- `--specialist` selects a compiled specialist definition directly. `--name` is required when creating or launching from `--specialist`.
- `--profile` selects a stored project profile. The command derives the source specialist from that profile, applies project-profile-stored defaults (managed-agent identity, workdir, auth override, prompt mode, durable env records, declarative mailbox config, headless/gateway posture, prompt overlay, any gateway mail-notifier appendix default, and any stored memo seed), and uses the active project overlay as the authoritative source context. Auth is still rendered by display name even though the stored relationship is auth-profile-backed. `--name` may be omitted when the selected profile stores a default managed-agent name; otherwise it remains required.
- Stored project-profile memo seeds apply their represented memo/pages components before prompt composition and provider startup. Direct `--specialist` creates or launches do not apply one because no reusable project profile was selected, and there is no one-shot memo-seed override flag on the create or launch surface.
- Direct launch-time overrides such as `--auth`, `--workdir`, `--name`, `--mail-transport`, `--mail-root`, and `--mail-account-dir` win over project-profile defaults but never rewrite the stored project profile. The next create or launch from the same profile will see the original stored defaults again.
- `--managed-header` and `--no-managed-header` are mutually exclusive one-shot overrides. They win over the stored project-profile managed-header policy for the current birth only and never rewrite the stored project profile.
- When neither managed-header flag is supplied, `create` and `launch` inherit policy from the selected profile when one is present; otherwise they fall back to the default enabled behavior.
- `project agents create`, `launch`, and `rebuild` also accept repeatable `--managed-header-section SECTION=enabled|disabled` one-shot section overrides. These win over stored project-profile section policy for the named section and never rewrite the stored project profile.
- `--append-system-prompt-text` and `--append-system-prompt-file` are mutually exclusive one-shot appendix inputs. They append after any resolved project-profile prompt overlay and never rewrite the stored specialist or project profile.
- Easy-instance inspection (`project agents list` and `project agents get`) reports the originating project-profile identity in addition to the originating specialist when runtime-backed state makes both resolvable.
- `--name` is the managed-agent instance name and also seeds the default filesystem mailbox identity when mailbox association is enabled.
- A managed launch starts a gateway on loopback. The default foreground gateway runs in an auxiliary tmux window. Select `--gateway-background` for a separate process or `--gateway-port` for a fixed port. On `project agents create`, these options persist into `gateway/desired-config.json` without starting a listener until `agents single ... start`.
- Positive `--gateway-tui-*` timing options apply only to parser-backed terminal launches (such as Claude or Kimi TUI, or an explicitly env-forced legacy Codex `local_interactive` launch). Structured TUI backends (`codex_app_server_tui` and `hermes_tui`) use native readiness and reject parser timing overrides before brain preparation. An explicit `--no-gateway` create or launch records permanent bare mode.
- `--no-gateway` is mutually exclusive with `--gateway-port`, `--gateway-background`, and any `--gateway-tui-*` override.
- `--workdir` overrides only the agent runtime cwd; the selected project overlay, specialist source, runtime root, jobs root, and default mailbox root remain pinned to the selected project.
- the command honors the stored specialist launch posture instead of injecting a separate prompt-mode policy at launch time.
- Kimi automation is selected through stored `launch.prompt_mode: unattended` or project/profile `--prompt-mode unattended`. Do not pass Kimi `--yolo` as a Houmao launch control, and ordinary managed Kimi TUI launch does not require raw `--auto` overrides.
- Repeatable `--env-set NAME=value|NAME` applies one-off env to the current live generation on `project agents launch` only (`create` and `rebuild` reject `--env-set`). Bare `NAME` resolves from the launch owner's environment. Later `start` and `restart` operations restore durable inputs.
- `--mail-transport filesystem` selects the filesystem mailbox. Set `--mail-root` to override the stored filesystem root, `HOUMAO_GLOBAL_MAILBOX_DIR`, or the project's mailbox directory. Use `--mail-account-dir` for a symlink-backed private mailbox directory.
- `--mail-account-dir` must resolve outside the shared mailbox root; safe launch fails if the address slot already exists as a real directory or as a symlink to a different target.
- `--mail-transport email` is reserved for a future real-email path and currently fails fast as not implemented.
- A required gateway startup failure rolls back the new body and its publication. The launch exits unsuccessfully. Delegated launches apply the same startup contract.
- Project-backed create, launch, and rebuild also accept `--workdir`; the selected project stays authoritative for overlay-local defaults even if the runtime cwd points somewhere else.

#### Headless Display Options

`project profile create|set` saves these settings for future launches. `project agents launch` accepts the same flags as one-shot overrides with either `--specialist` or `--profile`.

| Flag | Values | Fallback |
|---|---|---|
| `--headless-display-style` | `plain`, `json`, `fancy` | `plain` |
| `--headless-display-detail` | `concise`, `detail` | `concise` |

Each field uses the launch flag, then the stored profile value, then its fallback. Houmao rejects a direct or inherited display value if the resolved run mode is `tui`, `service`, or `web`. Use `--mode headless` when the tool supports headless mode.

On an existing profile named `worker-display`, the following commands save `fancy` and `detail`, launch an instance with `json` and `detail`, then clear only the saved detail setting.

```bash
houmao-mgr project profile set --name worker-display \
  --mode headless --headless-display-style fancy --headless-display-detail detail
houmao-mgr project agents launch --profile worker-display --name display-worker \
  --headless-display-style json
houmao-mgr project profile set --name worker-display --clear-headless-display-detail
```

Use `--clear-headless-display-style` to clear just the saved style. A `set` command rejects setting and clearing the same field together. `project profile get` shows authored values under `defaults.posture`. The runtime manifest records the effective values under `launch_plan.metadata` and supplies them when the instance resumes, starts, or restarts.

`plain` and `fancy` omit reasoning text at `concise` detail and show provider-supplied reasoning at `detail`. `json` prints canonical events at both detail levels, including reasoning events when available. JSON `detail` adds `provider_event_type` and `raw` fields to each event payload.

These flags configure the live headless tmux pane. Use `--print-json` for structured CLI responses and `turn events --detail detail` for detailed event replay. [Output Style](#output-style) · [Turn Events](agents-turn.md#events)

#### Tool Parameter Options

- `project specialist create|set`, `project profile create|set`, `internals native-agent recipes add|set`, and `internals native-agent launch-dossiers add|set` accept `--tool-params <json-or-@path>`. The project compatibility commands `project agents presets add|set` and `project agents launch-profiles add|set` accept the same input.
- Use inline JSON or a YAML or JSON file prefixed with `@`. The `set` commands deep-merge the mapping. Use `--clear-tool-params` to drop the stored mapping. Inspection commands return the authored layer under `tool_params`.
- `internals native-agent brain build`, `agents launch`, and `project agents launch` accept `--tool-params` for a single build or launch. With `project agents launch --executor`, relative file paths resolve against the selected project directory on the execution owner.
- List or clone DSH setup bundles with `project agents tools dsh setups list` or `setups add --name custom --from default`.

#### `project mailbox`

`project mailbox` mirrors the generic mailbox-root CLI, but automatically targets `mailbox/` under the active overlay root selected by `HOUMAO_PROJECT_OVERLAY_DIR` or ambient discovery under `HOUMAO_PROJECT_OVERLAY_DISCOVERY_MODE`.

| Subcommand | Description |
|---|---|
| `init`, `status`, `register`, `unregister`, `repair`, `cleanup`, `clear-messages`, `export` | Perform mailbox-root lifecycle operations against `.houmao/mailbox`. |
| `accounts list|get` | Inspect mailbox registrations under the project mailbox root. |
| `messages list|get` | Inspect structural message projections under the project mailbox root. |

`project mailbox register` enforces the same exclusive ownership rule as generic registration. The project-selected store must match the selected registry configuration; it never silently reconfigures the registry or creates another offline group.

`project mailbox clear-messages` mirrors the generic delivered-message reset, but targets the selected overlay mailbox root automatically.

`project mailbox export --output-dir <dir> (--all-accounts | --address <full-address>...) [--symlink-mode materialize|preserve]` mirrors the generic export behavior, but targets `mailbox/` under the selected project overlay and includes the selected overlay details in the structured result.

`project mailbox messages list|get` follows the same structural-only contract as `houmao-mgr mailbox messages list|get`; use `houmao-mgr agents single ... email ...` or `houmao-mgr agents self email ...` when the workflow needs actor-scoped unread/read follow-up state.

### `internals` — Internal utility commands

```
houmao-mgr internals [OPTIONS] COMMAND [ARGS]...
```

Internal Houmao utility commands for agents and maintainers.

The primary subgroup is `internals graph`, which provides NetworkX-backed helpers for loop plan authoring, structural analysis, and low-level graph manipulation. All graph commands use NetworkX node-link JSON as their interchange format.

For the full subcommand reference, see [internals](internals.md).

---

**Removed entrypoints:** `houmao-cli`, standalone `houmao-server`, and `houmao-mgr server ...` are retired. Use `houmao-mgr` for local workflows and `houmao-passive-server` for the maintained server API surface.
