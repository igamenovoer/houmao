## ADDED Requirements

### Requirement: CLI reference documents minimal home and process lifecycle verbs

`docs/reference/cli/houmao-mgr.md`, `docs/getting-started/launch-profiles.md`, and `docs/reference/run-phase/session-lifecycle.md` SHALL document the home-lifecycle verbs (`project agents create`, `launch`, `rebuild`), the process-lifecycle verbs (`agents single ... start`, `stop`, `restart`, `remove`; `agents self restart`), and the three persisted states (`active`, `stopped`, `retired`), omitting retired `relaunch`, `launch --reuse-home`, `launch --force`, `cleanup session`, and `relaunching`.

#### Scenario: Reader finds distinct home and process verbs in CLI reference

- **WHEN** a reader opens `docs/reference/cli/houmao-mgr.md`
- **THEN** `project agents` documents `create`, `launch`, and `rebuild` without `--reuse-home` or `--force`
- **AND THEN** `agents single` documents `start`, `stop`, `restart`, and `remove`, `agents self` documents `restart`, and `relaunch` and `cleanup session` are omitted as active surfaces

## MODIFIED Requirements

### Requirement: CLI reference documents relaunch chat-session selection

The CLI reference SHALL document `--chat-session-mode` (`new`, `tool_last_or_new`, `exact`) and `--chat-session-id` on `houmao-mgr agents single ... start`, `agents single ... restart`, and `agents self restart`, explaining fresh-chat default on first start, provider-native ID requirements for `exact`, and headless next-turn timing.

#### Scenario: Reader Chooses a Chat Session at Relaunch

- **WHEN** a reader checks selected-agent chat-session flags
- **THEN** the reference documents `agents single --agent-id <id> start|restart` and `agents single --agent-name <name> start|restart` with modes `new`, `tool_last_or_new`, and `exact`, plus active refresh via `agents self restart`

#### Scenario: Reader finds latest-chat relaunch example

- **WHEN** a reader looks up chat continuation in `docs/reference/cli/houmao-mgr.md`
- **THEN** the reference includes an example using `agents single ... start|restart --chat-session-mode tool_last_or_new` rather than retired `relaunch` or a raw provider CLI command

#### Scenario: Reader sees exact id validation

- **WHEN** a reader looks up chat-session mode `exact`
- **THEN** the reference states that a provider-native chat-session id is required and does not imply Houmao always infers it for TUI sessions

#### Scenario: Reader understands headless relaunch timing

- **WHEN** a reader looks up chat-session selection for a native headless managed agent
- **THEN** the reference states that `start`/`restart` records the selector for the next managed prompt and does not send a prompt itself

### Requirement: CLI reference documents degraded and stale recovery paths

The CLI reference SHALL document degraded and stale active recovery under `agents single ... stop`, `agents single ... restart`, and `agents single ... remove --force --purge`, stating that these commands probe the recorded tmux socket before acting and linking to `docs/reference/run-phase/degraded-stale-recovery.md`.

#### Scenario: Reader discovers recovery from CLI reference

- **WHEN** a reader reads the `agents single ... stop`, `restart`, or `remove` CLI description
- **THEN** they see mention of the degraded/stale recovery path and a link to `docs/reference/run-phase/degraded-stale-recovery.md`

### Requirement: CLI reference documents cleanup purge-registry flag

The CLI reference SHALL document `agents single ... remove --purge` and `remove --force --purge`, explaining that `remove` retires stopped records by default, `--purge` deletes the registry entry completely, `--force` tears down live or confirmed broken active sessions first, and `cleanup logs|mailbox` remain separate maintenance commands.

#### Scenario: Reader understands purge-registry from CLI reference

- **WHEN** a reader reads the `agents single ... remove` CLI description
- **THEN** they see default retirement, `--purge` registry deletion, `--force --purge` for live or confirmed broken active authority, and preservation of managed memory
