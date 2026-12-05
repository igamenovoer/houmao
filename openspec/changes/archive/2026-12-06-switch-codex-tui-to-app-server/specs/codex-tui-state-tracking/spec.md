# Spec Delta

## MODIFIED Requirements

### Requirement: Codex TUI tracking is limited to the interactive Codex screen surface

The repository SHALL retain the deprecated `codex_tui` raw-screen-text app family strictly for historical replay and `HOUMAO_CODEX_LEGACY_TUI_TRACKING`-forced legacy fallback. It SHALL NOT be used by ordinary Codex `tui` UX (`codex_app_server_tui`), and SHALL NOT model structured Codex modes (`codex_app_server_tui`, `codex_app_server`, or `codex_headless`) through screen-scraping rules.

#### Scenario: Interactive Codex TUI is tracked from raw screen snapshots

- **WHEN** a host replays a historical recorded Codex artifact or captures raw interactive Codex pane snapshots under `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1`
- **THEN** the standalone tracker resolves Codex through the deprecated `codex_tui` tracked-TUI capability and emits a retirement warning
- **AND THEN** state reduction is based on those raw interactive TUI snapshots

#### Scenario: Structured headless Codex modes stay outside tracked-TUI scope

- **WHEN** a repo-owned flow uses a structured Codex control mode (`codex_app_server_tui`, `codex_app_server`, or `codex_headless`) with an upstream machine contract rather than raw interactive screen snapshots
- **THEN** that flow does not require or instantiate the `codex_tui` tracked-TUI capability for its state semantics
- **AND THEN** the tracked-TUI subsystem does not re-model that structured contract through screen-scraping rules

## ADDED Requirements

### Requirement: Codex TUI state tracking is deprecated and warns on every use

The `codex_tui` screen-scraping detector and legacy Codex `local_interactive` tracking path SHALL be marked as planned for retirement. Ordinary Codex UX SHALL NOT offer or select them. Whenever `codex_tui` tracking is invoked via `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1`, historical replay, or read-only inspection/stop of a pre-existing legacy session, Houmao SHALL emit an explicit deprecation warning directing users to the default `codex_app_server_tui` backend.

#### Scenario: Using forced legacy Codex TUI tracking emits a retirement warning

- **WHEN** an operator forces `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` to run or track a Codex `local_interactive` session
- **THEN** Houmao emits a visible warning stating that Codex TUI state tracking is deprecated and planned for retirement in favor of the default app-server-backed Codex TUI

#### Scenario: Historical Codex replay remains functional with a deprecation warning

- **WHEN** a developer replays frozen `0.162.1` Codex recordings through `shared_tui_tracking`
- **THEN** the retained `0.162.x` `codex_tui` detector reduces the recording with its existing qualification behavior while emitting a deprecation warning
