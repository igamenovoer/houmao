## ADDED Requirements

### Requirement: Runtime supports non-starting session creation and in-place stopped-home rebuild

For every stopped-revival-capable backend, the runtime SHALL support `create` (persisting `has_started = false`, `native_surface = null`, planned tmux metadata, resolved mailboxes, and managed gateway `desired-config.json` without live processes) and `rebuild` (re-projecting Houmao-managed home files onto a `stopped` home while keeping `agent_id`, provider files, and session continuity). Pre-commit failures SHALL skip registry publication and roll back fresh Hermes profiles.

#### Scenario: Create persists managed gateway configuration without starting listeners

- **WHEN** an operator creates a managed agent with `--gateway-port 18080`, `--gateway-background`, and `--plugins-config plugins.yaml`
- **THEN** the session directory stores the validated session manifest (`has_started = false`, `native_surface = null`), gateway capability manifest, and `desired-config.json` with port, background mode, and plugin selection
- **AND THEN** no tmux server, provider process, gateway listener, or `relaunch-continuity.json` is created

#### Scenario: Web-mode create persists prepared manifest without a live browser surface

- **WHEN** an operator runs `project agents create --profile web-worker --mode web`
- **THEN** the session manifest persists with `mode = "web"`, `has_started = false`, `native_surface = null`, and a prepared backend state
- **AND THEN** no web server process is started

#### Scenario: Rebuild updates home projections while preserving session root and gateway continuity

- **GIVEN** a `stopped` managed agent whose session root holds durable gateway access config and `queue.sqlite`
- **WHEN** an operator runs `project agents rebuild --agent-id <id> --profile reviewer`
- **THEN** Houmao rebuilds Houmao-managed home files in place onto the preserved home, refreshes the session manifest's launch plan and effective prompt, preserves existing `desired-config.json` unless overridden, and leaves `lifecycle.state = "stopped"` with `stop_reason = "rebuilt"`

### Requirement: Starting a never-started stopped session uses first-launch chat-session semantics

When `agents single ... start` starts a `stopped` session with `has_started = false`, the runtime SHALL skip live-body gateway recovery, SHALL default chat-session selection to `new` (ignoring any launch-profile stored restart chat-session policy) unless `--chat-session-mode` is explicitly supplied, and SHALL persist `has_started = true` once live so later `stop` and `start`/`restart` cycles follow normal continuation policy.

#### Scenario: First start of a created agent ignores stored profile restart chat policy

- **GIVEN** a launch profile storing chat-session policy `tool_last_or_new` and an agent created with `project agents create`
- **WHEN** the operator runs `houmao-mgr agents single --agent-id <id> start` without `--chat-session-mode`
- **THEN** the first live start opens a fresh chat (`new`), attaches the persisted gateway configuration, and sets `has_started = true`
- **AND WHEN** the agent is later stopped and started again without `--chat-session-mode`
- **THEN** the second `start` applies the profile's stored `tool_last_or_new` policy

## MODIFIED Requirements

### Requirement: Runtime can revive stopped tmux-backed managed sessions without rebuilding the home

The runtime SHALL start any `stopped` relaunchable managed session via `agents single ... start`, reusing its existing home, logical `agent_id`, session root, and persisted gateway configuration without rebuilding the home. It SHALL create the live tmux/provider surface, apply effective chat-session selection (respecting `has_started = false` first-launch semantics), attach the configured gateway, and publish an `active` registry record.

#### Scenario: Acceptance criteria

- **GIVEN** a `stopped` relaunchable managed agent (created, stopped, or rebuilt)
- **THEN** `agents single ... start` reuses the existing home and `agent_id`, creates a live tmux/provider surface, applies chat-session selection (`new`, `tool_last_or_new`, `exact`, defaulting to `new` when `has_started = false`), attaches the gateway from `desired-config.json`, and publishes an `active` record (rolling back partial state on startup failure)

#### Scenario: Local interactive stopped relaunch reuses home and continues provider chat

- **WHEN** a stopped local interactive Codex managed agent has already run once and preserves its runtime home and relaunchable registry record
- **AND WHEN** an operator runs `houmao-mgr agents single --agent-name reviewer start --chat-session-mode tool_last_or_new`
- **THEN** the runtime creates a new tmux-backed provider surface on the existing managed home and starts the provider with latest-chat continuation arguments

#### Scenario: Headless stopped relaunch restores a turn-ready tmux surface

- **WHEN** a stopped headless managed agent preserves its runtime home and relaunchable registry record
- **AND WHEN** an operator runs `houmao-mgr agents single --agent-id agent-123 start`
- **THEN** the runtime creates a turn-ready tmux-backed headless surface, attaches its configured gateway, and updates the registry record to `active`

#### Scenario: Stopped relaunch fails without supported relaunch authority

- **WHEN** a stopped managed-agent manifest lacks the metadata needed to rebuild provider-start runtime state
- **AND WHEN** an operator runs `houmao-mgr agents single --agent-id <id> start`
- **THEN** the runtime returns an explicit error without silently creating a fresh launch

### Requirement: Active relaunch remains distinct from stopped-session revival

`agents single ... restart` (and `agents self restart` for healthy current-session refresh) SHALL handle `active` (healthy, `degraded_missing_primary`, or `stale_missing_session`) sessions, while `agents single ... start` SHALL handle `stopped` sessions. `restart` SHALL recover a dead gateway on an intact live body, rebuild degraded primary surfaces, or revive stale sessions with readable manifest authority.

#### Scenario: Acceptance criteria

- **GIVEN** a managed agent in `active` or `stopped` state
- **THEN** `agents single ... start` activates `stopped` records (rejecting healthy `active` records), while `agents single ... restart` refreshes or recovers `active` (healthy, degraded, or stale) records and recovers dead gateways when the original body is verified live

#### Scenario: Active relaunch rebuilds a degraded primary surface

- **WHEN** an operator runs `houmao-mgr agents single --agent-id <id> restart` on a `degraded_missing_primary` active session
- **THEN** `restart` rebuilds the stable primary tmux surface in the existing session and continues provider startup for the same logical managed agent

#### Scenario: Degraded relaunch rebuilds gateway alongside the primary surface

- **WHEN** `restart` recovers `degraded_missing_primary` and an auxiliary gateway window still exists in the surviving tmux session
- **THEN** the runtime kills the surviving gateway window before rebuilding the primary surface and reprovisions the gateway after startup

#### Scenario: Stale active relaunch without preserved authority fails explicitly

- **WHEN** an operator runs `houmao-mgr agents single --agent-id <id> restart` on a `stale_missing_session` active record whose manifest authority is unreadable
- **THEN** `restart` fails explicitly and points the operator to `remove --force --purge` and fresh `project agents launch`

#### Scenario: Stale active relaunch uses stopped-session revival semantics

- **WHEN** an operator runs `houmao-mgr agents single --agent-id <id> restart` on a `stale_missing_session` active record with readable manifest authority
- **THEN** the runtime revives a fresh live tmux container on the preserved home and republishes `active` lifecycle metadata for the same logical managed agent

#### Scenario: Stopped-session revival publishes a fresh active authority

- **WHEN** `agents single --agent-id <id> start` succeeds on a `stopped` record (created, stopped, or rebuilt)
- **THEN** the runtime manifest records the live surface and `has_started = true`, the registry transitions to `active`, and live command routing uses the started record

## REMOVED Requirements

### Requirement: Managed local force takeover replaces the live predecessor before replacement publication
**Reason**: Implicit live takeover during `project agents launch` is retired in favor of explicit process-lifecycle commands.
**Migration**: Run `agents single --agent-id <id> stop` + `project agents rebuild` + `start`, or `agents single --agent-id <id> remove --force --purge` + `project agents launch`.

### Requirement: Managed force modes define cleanup boundaries for replacement launch
**Reason**: Dual `--force keep-stale|clean` modes are retired in favor of explicit `rebuild` (preserve home) and `remove --force --purge` (clean removal).
**Migration**: Use `project agents rebuild` to keep the home or `agents single --agent-id <id> remove --force --purge` before `project agents launch`.

### Requirement: Managed local reused-home launch restarts one stopped logical agent on its preserved home
**Reason**: Reused-home startup is split cleanly into `project agents rebuild` (home update) and `agents single ... start` (process start).
**Migration**: Use `houmao-mgr project agents rebuild --agent-id <id> ...` followed by `houmao-mgr agents single --agent-id <id> start`.

### Requirement: Managed local reused-home restart preserves non-destructive continuity boundaries
**Reason**: Preserved-home continuity boundaries are now owned directly by `project agents rebuild` on a `stopped` agent.
**Migration**: Use `houmao-mgr project agents rebuild --agent-id <id> ...` on a `stopped` agent.
