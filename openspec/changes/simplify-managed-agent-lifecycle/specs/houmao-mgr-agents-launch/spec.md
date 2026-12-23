## ADDED Requirements

### Requirement: Project agents create materializes a stopped managed home without starting

`houmao-mgr project agents create` SHALL materialize a managed home, memory seed, optional Agent Definition workspace, session manifest (`has_started = false`, `native_surface = null`), and non-live gateway `desired-config.json` from `--profile` or `--specialist`, publishing a `stopped` (`relaunchable = true`, `stop_reason = "created"`) record without starting live processes. It SHALL reject `--env-set` and existing owners and SHALL never mutate stored profiles.

#### Scenario: Create materializes a profile-backed agent in stopped state

- **WHEN** an operator runs `houmao-mgr project agents create --profile reviewer`
- **THEN** Houmao resolves all launch-profile layers and writes the brain home, effective prompt, memory root, session manifest, and gateway desired configuration on disk
- **AND THEN** no tmux session, provider process, or gateway listener is started
- **AND THEN** the command reports `lifecycle_state = "stopped"`, `stop_reason = "created"`, `native_surface = null`, and omits interactive tmux auto-attach

#### Scenario: Create rejects one-off live env overrides and existing live owners

- **WHEN** an operator runs `houmao-mgr project agents create --profile reviewer --env-set FOO=bar`
- **THEN** validation fails before creating any home or registry entry and explains that `--env-set` applies only to live launches
- **AND WHEN** an agent with the resolved `agent_id` already exists
- **THEN** `create` fails without mutating the existing agent

### Requirement: Project agents rebuild re-applies birth inputs onto a stopped home

`houmao-mgr project agents rebuild --agent-id <id>` SHALL re-project Houmao-managed home files from `--profile` or `--specialist` onto one compatible `stopped` agent's preserved home (same runtime root and tool family), preserving `agent_id`, provider-local history, memory, and session/gateway continuity while leaving the agent `stopped` (`stop_reason = "rebuilt"`). It SHALL reject `active`, `retired`, missing, or mismatched targets and `--env-set`.

#### Scenario: Rebuild refreshes a stopped home while preserving provider history and session state

- **GIVEN** a `stopped` managed agent `<id>` with provider-local chat files in its home and durable gateway access rules in its session root
- **WHEN** the operator updates profile `reviewer` and runs `houmao-mgr project agents rebuild --agent-id <id> --profile reviewer`
- **THEN** Houmao rewrites Houmao-managed prompt, skill, auth, and config projections onto the same home directory without allocating a new `agent_id` or deleting provider-local history or gateway access state
- **AND THEN** the agent remains `stopped` with `stop_reason = "rebuilt"` until started with `houmao-mgr agents single --agent-id <id> start`

#### Scenario: Rebuild rejects a live active agent or tool mismatch

- **WHEN** an operator runs `houmao-mgr project agents rebuild --agent-id <id> --profile reviewer` while `<id>` is `active` or when `reviewer` selects a different CLI tool
- **THEN** the command fails before modifying the home, session manifest, or registry record

### Requirement: Project agents launch is fresh birth only

`houmao-mgr project agents launch` SHALL perform fresh birth (`create` followed by `start`) for a new managed agent. It SHALL NOT accept `--reuse-home` or `--force`, and SHALL fail cleanly if an existing `active` or `stopped` agent already owns the resolved `agent_id`.

#### Scenario: Launch rejects retired reuse-home and force flags

- **WHEN** an operator runs `houmao-mgr project agents launch --profile reviewer --reuse-home` or `--force`
- **THEN** the command fails with guidance to use `project agents rebuild` + `agents single ... start` (to keep a home) or `agents single ... remove --force` + `project agents launch` (for a clean slate)
