# Spec Delta

## MODIFIED Requirements

### Requirement: Passive server creates and removes per-agent TUI observers based on the discovery index

The passive server SHALL maintain a `TuiObservationService` that reconciles active observers against the current discovery index on each observation poll cycle.

The service SHALL create an `AgentTuiObserver` when discovery finds a parser-backed `tui` agent with a terminal native surface and `terminal.session_name`. When an agent disappears from the index, the service SHALL remove and clean up its observer.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The observation service SHALL start during server startup (after discovery) and stop during server shutdown.

An interactive Web agent SHALL use structured native observation instead of an `AgentTuiObserver`, even when registry metadata includes its supervisory tmux session. Disappearance SHALL clean up that agent's Web observation independently of terminal observers.

#### Scenario: Observer created when agent is discovered

- **WHEN** the discovery index contains a parser-backed `tui` agent with agent_id `abc123`, a terminal surface, and a live tmux session
- **AND WHEN** no observer exists for `abc123`
- **THEN** the observation service creates an `AgentTuiObserver` for `abc123`

#### Scenario: Observer removed when agent disappears

- **WHEN** an observer exists for agent_id `abc123`
- **AND WHEN** the discovery index no longer contains `abc123`
- **THEN** the observation service removes and cleans up the observer for `abc123`

#### Scenario: Observer is not duplicated for an already-observed agent

- **WHEN** an observer already exists for agent_id `abc123`
- **AND WHEN** the discovery index still contains `abc123`
- **THEN** the observation service keeps the existing observer without replacement

#### Scenario: DSH Web Has a Supervisory Terminal

- **WHEN** discovery finds `dsh_web` with a Web native surface and a tmux supervisor
- **THEN** the passive server selects native Web observation and creates no terminal TUI parser for that pane

#### Scenario: A service has a supervisory tmux session

- **WHEN** the passive server discovers a `service` agent with an owner pane
- **THEN** it reads verified native service observation and never installs a TUI parser for the owner pane

#### Scenario: Hermes TUI Has a Live Terminal

- **WHEN** discovery finds Hermes in tui mode with a live terminal and structured native control
- **THEN** the passive server uses the structured control source and publishes its non-secret terminal handoff
- **AND THEN** discovery and removal do not create or retain a terminal-text observer for Hermes

#### Scenario: Codex App-Server TUI Has a Live Terminal

- **WHEN** discovery finds Codex in `tui` mode with backend `codex_app_server_tui` and a live tmux terminal
- **THEN** the passive server uses the structured native control source and publishes its non-secret terminal handoff
- **AND THEN** discovery and removal do not create or retain a parser-backed `AgentTuiObserver` for Codex

### Requirement: Compact agent state endpoint returns observation summary

`GET /houmao/agents/{agent_ref}/state` SHALL resolve the agent and report compact state from its qualified source. Parser-backed state contains:
- `agent_id`, `agent_name`
- `diagnostics` summary (availability, transport state, process state, parse status)
- `surface` signals (accepting_input, editing_input, ready_posture)
- `turn` state (phase)
- `last_turn` state (result, source, updated_at_utc)
- `stability` metadata (stable, stable_for_seconds, stable_since_utc)

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The compact endpoint SHALL NOT include `probe_snapshot` or `parsed_surface`.

The endpoint SHALL return 404 if the agent is not found, 409 if ambiguous, and 503 if its required observation source has not initialized.

For headless and service modes, the endpoint SHALL project native turn or connection evidence for the recorded mode and expose unavailable evidence explicitly. For an interactive Web agent, the endpoint SHALL return a Web-discriminated compact state with common identity, diagnostics, turn, and admission facts sourced from native observation. It SHALL NOT require a terminal observer or fabricate terminal signal fields. Missing or stale Web authority SHALL produce explicit unavailable semantics.

#### Scenario: Compact state returned for observed agent

- **WHEN** the agent `abc123` has an active observer with tracked state
- **THEN** `GET /houmao/agents/abc123/state` returns 200 with diagnostics, surface, turn, stability fields

#### Scenario: Compact state omits probe and parsed surface

- **WHEN** the agent has a fully parsed observation
- **THEN** the compact response does NOT include `probe_snapshot` or `parsed_surface` fields

#### Scenario: Agent not found returns 404

- **WHEN** no agent matches the `agent_ref`
- **THEN** the endpoint returns 404

#### Scenario: Compact Web State Is Available Without a Terminal Observer

- **WHEN** verified structured Web observation exists for the bound DSH session
- **THEN** the compact state route returns native Web state without requiring a terminal observer

#### Scenario: Idle service without a terminal observer

- **WHEN** a service owner reports a verified idle session
- **THEN** the compact response uses the service observation source and includes its actual admission state

#### Scenario: Hermes TUI State Uses Native Observation

- **WHEN** the passive server resolves a Hermes TUI agent
- **THEN** the compact state identifies the TUI mode, verified native activity, and terminal attachment separately
- **AND THEN** unavailable native observation leaves the pane reference inspectable without reporting the agent ready from terminal rendering

#### Scenario: Codex App-Server TUI State Uses Native Observation

- **WHEN** the passive server resolves a `codex_app_server_tui` agent
- **THEN** the compact state identifies `tui` mode, verified native activity and readiness, and `terminal_attachment` separately
- **AND THEN** unavailable native observation leaves the pane reference inspectable without reporting the agent ready from terminal rendering

### Requirement: Detailed agent state endpoint returns full observation

`GET /houmao/agents/{agent_ref}/state/detail` SHALL extend compact state and use its 404/409/503 rules. Structured TUI, headless, service, and Web agents SHALL use their native detail models and omit terminal parser fields.

#### Scenario: Parser-Backed Detail Exposes Its Existing Fields

- **WHEN** the route returns parser-backed terminal detail
- **THEN** it adds `probe_snapshot` with `observed_at_utc`, `pane_id`, `pane_pid`, `captured_text_hash`, `captured_text_length`, `captured_text_excerpt`, and `matched_process_names`
- **AND THEN** `parsed_surface` includes `parser_family`, `availability`, `business_state`, `input_mode`, and `ui_context` when it is available

#### Scenario: Detail state includes probe and parsed surface

- **WHEN** the agent has a fully parsed observation
- **THEN** `GET /houmao/agents/abc123/state/detail` returns 200 with `probe_snapshot` and `parsed_surface` included

#### Scenario: Detail state with diagnostics-only observation

- **WHEN** the parser-backed agent's TUI process is down
- **THEN** the detail response includes diagnostics but `parsed_surface` is null

#### Scenario: Web Detail Does Not Contain Parsed Console State

- **WHEN** the agent is interactive DSH Web
- **THEN** the detail response identifies its Web surface and native execution state
- **AND THEN** the supervisor's log excerpt is not represented as a parsed agent interface

#### Scenario: Service owner loses its native connection

- **WHEN** the owner remains discoverable after a service exits
- **THEN** detail reports the unavailable connection and retains only attributable last-known evidence

#### Scenario: Hermes TUI Detail Uses Native Evidence

- **WHEN** a caller requests details for a Hermes TUI agent
- **THEN** detail includes native control status and terminal attachment and omits parser fields

#### Scenario: Codex App-Server TUI Detail Uses Native Evidence

- **WHEN** a caller requests details for a `codex_app_server_tui` agent
- **THEN** detail includes native control status, live turn activity, and terminal attachment and omits terminal parser fields

## ADDED Requirements

### Requirement: Passive server logs a retirement warning when observing legacy Codex TUI agents

When the passive server discovers and attaches a parser-backed `AgentTuiObserver` for a pre-existing or env-forced legacy Codex `local_interactive` agent, it SHALL emit a deprecation warning noting that Codex TUI state tracking is planned for retirement while continuing read-only observation.

#### Scenario: Legacy Codex local_interactive agent triggers a retirement warning in passive observation

- **WHEN** discovery finds a legacy Codex agent recorded with `backend="local_interactive"`
- **THEN** the passive server logs a retirement warning when initializing its `AgentTuiObserver` and serves read-only state inspection normally
