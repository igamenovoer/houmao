## ADDED Requirements

### Requirement: Agents single scope exposes start, stop, restart, and remove as the process lifecycle

`houmao-mgr agents single` SHALL expose `start`, `stop`, `restart`, and `remove` as the maintained single-agent lifecycle verbs and retire `relaunch`. `start` SHALL transition `stopped -> active`; `stop` SHALL transition `active`/broken `-> stopped`; `restart` SHALL restart or recover `active`/broken agents in place; and `remove` SHALL delete `stopped` (or `--force` stopped) sessions and retire or `--purge` the registry record.

#### Scenario: Start activates a stopped agent and rejects a healthy active agent

- **GIVEN** a `stopped` managed agent `<id>` (created, stopped, or rebuilt)
- **WHEN** an operator runs `houmao-mgr agents single --agent-id <id> start`
- **THEN** Houmao starts the agent on its existing home and persisted gateway configuration and transitions it to `active`
- **AND WHEN** an operator runs `start` on a healthy `active` agent
- **THEN** the command fails clearly and directs the operator to `agents single --agent-id <id> restart`

#### Scenario: Restart handles live refresh, broken recovery, and chat-session switching

- **WHEN** an operator runs `houmao-mgr agents single --agent-id <id> restart` on a healthy, degraded, or stale `active` agent
- **THEN** Houmao recovers a dead gateway when the live body is verified intact, or restarts the provider and gateway surface in place without rebuilding the home
- **AND WHEN** an operator runs `agents single --agent-id <id> relaunch`
- **THEN** the CLI rejects the retired verb and directs the operator to `start` or `restart`

## MODIFIED Requirements

### Requirement: Agents self scope operates on the verified current managed runtime

`houmao-mgr agents self` SHALL target the verified managed runtime without explicit selectors. Its maintained families SHALL include `identity`, `state`, `capabilities`, `control`, `restart`, `gateway`, `email`, `mailbox`, `memory`, `files`, `turn`, and `operations` (plus installed plugin commands). `agents self restart` SHALL refresh only the caller's active surface; `agents self` SHALL omit `relaunch`, `start`, `stop`, `remove`, and `cleanup`.

#### Scenario: Acceptance criteria

- **GIVEN** a caller running `houmao-mgr agents self ...` inside a verified managed runtime
- **THEN** self commands omit `--agent-id`, `--agent-name`, and `--current-session`, `agents self restart` refreshes only the active current session, and `agents self` omits `relaunch`, `start`, `stop`, `remove`, and `cleanup`

#### Scenario: Self identity requires an existing managed runtime

- **WHEN** an operator runs `houmao-mgr agents self identity` inside a manually started tmux session that lacks verified managed launch authority
- **THEN** the command fails and explains that a verified managed runtime is required
- **AND THEN** it leaves the manual process and its files untouched

#### Scenario: Self command resolves current tmux identity

- **WHEN** an agent runs `houmao-mgr agents self identity` inside its own registered managed tmux session
- **THEN** the command locates the runtime manifest through the current session and verifies it
- **AND THEN** the output reports the manifest's identity without requiring `--agent-id` or `--agent-name`

#### Scenario: Self relaunch refreshes active current session

- **WHEN** an agent runs `houmao-mgr agents self restart` inside its own registered managed tmux session
- **THEN** the command resolves current-session manifest authority and refreshes the active tmux-backed primary surface without selected-agent stopped startup or degraded/stale registry recovery
- **AND WHEN** an agent runs retired `houmao-mgr agents self relaunch`
- **THEN** the CLI rejects it and directs the caller to `houmao-mgr agents self restart`

#### Scenario: Self command fails outside managed session

- **WHEN** an operator runs `houmao-mgr agents self email status` with no verified current managed runtime
- **THEN** the command fails clearly
- **AND THEN** the diagnostic explains what owning session or runtime-owned context is required

#### Scenario: Self scope omits destructive lifecycle controls

- **WHEN** an operator runs `houmao-mgr agents self --help`
- **THEN** the help output lists current-session `control` (`prompt`, `interrupt`) and `restart`, and omits `relaunch`, `start`, `stop`, `remove`, and `cleanup`
- **AND THEN** the help directs selected-agent `start`, `stop`, `restart`, and `remove` to `houmao-mgr agents single --agent-id <id> ...`

#### Scenario: A Detached Hermes Tool Uses the Self Scope

- **WHEN** a current managed Hermes service or TUI tool invokes `agents self identity`, `agents self state`, or a supported self email command outside tmux
- **THEN** the command targets the verified current managed runtime without accepting an explicit agent selector and routes live operations through its launch-coupled gateway (or shared adapter if launched with `--no-gateway`)
- **AND THEN** terminal-specific operations continue to require their own supported authority
