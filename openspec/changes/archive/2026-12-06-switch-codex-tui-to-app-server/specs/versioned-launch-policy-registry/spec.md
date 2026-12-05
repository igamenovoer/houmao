# Spec Delta

## ADDED Requirements

### Requirement: Codex launch policy requires version 0.170.0 or later across all live backends

All packaged Codex launch-policy strategies SHALL declare `supported_versions: ">=0.170.0"`, covering `codex_app_server_tui`, `codex_app_server`, `codex_headless`, and the env-gated legacy `raw_launch` / `cao_rest` backends. Any live Codex launch detecting a version below `0.170.0` or an unparseable version SHALL fail compatibility validation before provider start.

#### Scenario: Codex 0.169.0 fails live launch validation

- **WHEN** any managed Codex launch (`codex_app_server_tui`, `codex_app_server`, `codex_headless`, or env-forced legacy `local_interactive`) detects Codex version `0.169.0`
- **THEN** launch-policy compatibility validation rejects the launch before starting the provider and reports the `>=0.170.0` requirement

#### Scenario: Codex 0.170.0 or later resolves the strategy for its backend

- **WHEN** a managed Codex launch detects Codex version `0.170.0` or newer (such as `0.173.0`)
- **THEN** launch-policy resolution selects the unique compatible strategy for the selected backend

### Requirement: Codex structured TUI strategy owns native app-server parameters and clean TUI home bootstrap

The Codex launch-policy registry SHALL provide unattended strategy coverage for `codex_app_server_tui` that validates credentials and pre-seeds workspace trust (`projects.<resolved_workdir>.trust_level`) and notice suppression in private `CODEX_HOME/config.toml` for modal-free TUI startup, while applying developer instructions, approval policy, and sandbox mode via native app-server thread parameters instead of legacy TUI CLI flags.

#### Scenario: Unattended codex_app_server_tui pre-seeds trust without conflicting app-server CLI args

- **WHEN** an unattended `codex_app_server_tui` launch resolves its launch policy in an untrusted workspace
- **THEN** the strategy pre-seeds runtime-home workspace trust and notice suppression in `CODEX_HOME/config.toml`
- **AND THEN** the app-server launch command omits incompatible legacy TUI flags while binding `approvalPolicy="never"`, `sandbox="danger-full-access"`, and native `developerInstructions` on the thread
