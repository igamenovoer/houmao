# managed-agent-run-modes Specification

## Purpose

Define how a Houmao launch selects a native interaction and process lifetime, and what operators can inspect or attach to after launch.

## Requirements

### Requirement: Run mode describes the selected native entrypoint

Houmao SHALL identify a managed launch with exactly one run mode. Headless executes one finite native CLI client per accepted prompt. The client can use an owned native daemon. Service keeps a native protocol connection alive across requests. TUI presents a native terminal UI and can use either terminal tracking or native structured control. Web presents the tool's native browser application.

#### Scenario: Logical history survives one-shot execution

- **WHEN** two headless requests continue a saved conversation
- **THEN** the second request starts a new native worker and uses the selected native conversation identity

#### Scenario: A Web application exposes a control API

- **WHEN** a browser host also accepts structured requests
- **THEN** its run mode is web and the adapter reports its supported control operations separately

#### Scenario: A Terminal Application Exposes a Control API

- **WHEN** a native terminal UI and the managed owner attach to the same native conversation
- **THEN** its run mode is tui
- **AND THEN** the adapter reports native structured control separately from terminal handoff

### Requirement: Selection resolves only a qualified tool and mode

Every managed birth path SHALL resolve to one qualified tool/mode/backend combination and reject unsupported combinations before mutating a home, predecessor, or registry. Codex `tui` SHALL default to `codex_app_server_tui`; legacy Codex `local_interactive` SHALL be permitted only when `HOUMAO_CODEX_LEGACY_TUI_TRACKING` is truthy (`1`, `true`, `yes`, or `on`), emitting a retirement warning. Hermes supports registered TUI, service, and headless combinations based on execution-context PATH lookup.

#### Scenario: An operator selects a terminal for DSH

- **WHEN** an operator explicitly requests DSH in tui mode on the supported reference build
- **THEN** launch reports the supported modes and leaves the intended predecessor and its home intact

#### Scenario: Default follows the birth surface

- **WHEN** a project launch omits direct and stored mode
- **THEN** Claude, Codex, and Kimi select tui, DSH selects web, and Hermes selects service
- **AND** Codex tui selects `codex_app_server_tui` by default when `HOUMAO_CODEX_LEGACY_TUI_TRACKING` is unset
- **AND** a passive headless birth explicitly selects headless and validates that pair

#### Scenario: Operator forces legacy Codex TUI tracking via environment variable

- **WHEN** `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` is set and a Codex `tui` birth runs
- **THEN** selection resolves to `local_interactive` and emits an explicit warning stating that Codex TUI state tracking is deprecated and planned for retirement

#### Scenario: Ordinary UX rejects explicit legacy Codex TUI backend without env override

- **WHEN** `HOUMAO_CODEX_LEGACY_TUI_TRACKING` is unset and a caller explicitly requests `backend="local_interactive"` for Codex
- **THEN** preflight rejects the request before modifying a home or taking over a predecessor and instructs the caller to use the default app-server TUI backend or set `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` only as a temporary legacy fallback

#### Scenario: An Operator Selects the Hermes Web Mode

- **WHEN** an operator requests web mode for Hermes
- **THEN** preflight rejects the combination and identifies tui, service, and headless as the supported Hermes modes
- **AND THEN** it leaves the intended predecessor and its home intact

### Requirement: Run mode and operator handoff are independent

The stored mode SHALL select the native entrypoint independently of prompt policy, executor, gateway attachment, or caller terminal availability. Native terminal handoff and key control require a verified terminal surface. Native Web handoff SHALL expose a safe browser origin and bound session, with browser opening under explicit operator control. An explicit gateway tmux attachment SHALL use the verified live tmux session and retain its console role and the stored run mode.

#### Scenario: A Web host has a tmux supervisor

- **WHEN** a Web launch completes from an interactive terminal
- **THEN** the manager reports the browser surface and safe connection information and keeps its log pane out of the automatic native terminal handoff

#### Scenario: A TUI starts without an interactive caller

- **WHEN** a script launches a supported TUI with unattended policy
- **THEN** the TUI starts under the configured supervisor and the launch result identifies how an operator can attach

#### Scenario: An operator opens the gateway terminal

- **WHEN** an authorized operator opens the live tmux session for an agent through its running gateway
- **THEN** the browser shows the existing session and the agent retains its stored native mode and native surface metadata
- **AND THEN** a supervisor console does not confer a provider TUI, terminal parser, or structured key control capability

### Requirement: Run mode belongs to the managed instance

Inspection and relaunch SHALL use the persisted mode and concrete backend for the selected execution owner, while profile default changes affect only future births. Unsupported historical schemas SHALL produce fresh-launch guidance. Pre-existing persisted Codex `local_interactive` instances SHALL allow read-only `state` inspection and `stop` without `HOUMAO_CODEX_LEGACY_TUI_TRACKING` (emitting a retirement warning), while `relaunch` SHALL require `HOUMAO_CODEX_LEGACY_TUI_TRACKING`.

#### Scenario: A profile changes after birth

- **WHEN** a profile changes from tui to service and an operator relaunches its existing TUI instance
- **THEN** the existing agent relaunches in its recorded tui mode

#### Scenario: Pre-existing legacy Codex TUI agent can be inspected and stopped without env override

- **WHEN** `HOUMAO_CODEX_LEGACY_TUI_TRACKING` is unset and an operator inspects or stops an existing persisted Codex `local_interactive` agent
- **THEN** read-only state inspection and stop succeed cleanly and emit a warning that legacy Codex TUI tracking is deprecated and planned for retirement

#### Scenario: Pre-existing legacy Codex TUI agent refuses relaunch without env override

- **WHEN** `HOUMAO_CODEX_LEGACY_TUI_TRACKING` is unset and an operator attempts to relaunch an existing persisted Codex `local_interactive` agent
- **THEN** relaunch fails explicitly before mutating runtime state and directs the operator to launch fresh on the default `codex_app_server_tui` backend or force `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1`

#### Scenario: A legacy ACP record is selected

- **WHEN** a retained RC2 per-turn ACP manifest is read by the new runtime
- **THEN** the operator receives the schema diagnostic and the record confers no service ownership
