# Spec Delta

## MODIFIED Requirements

### Requirement: Current Codex, Kimi, and Claude releases have evidence-backed profiles

The registry SHALL provide a retained deprecated Codex `0.162.x` profile qualified against frozen labeled Codex `0.162.1` recordings (preserved for historical replay and `HOUMAO_CODEX_LEGACY_TUI_TRACKING`-forced fallback only), a maintained Kimi `2.1.x` profile qualified against labeled kimi-code `2.1.1` recordings, and a maintained Claude `2.1.x` profile qualified against labeled Claude `2.1.296` recordings.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Older Codex 0.116.x and 0.144.x profiles SHALL NOT remain registered because Codex tracker resolution remains floor-gated at 0.162.1 with no fallback; older Kimi profiles SHALL NOT remain registered because Kimi support is floor-gated at 2.1.1 with no fallback; older Claude profiles qualified around 2.1.81 SHALL NOT remain registered because Claude support is floor-gated at 2.1.296 with no fallback.

#### Scenario: Current installed tools resolve current profiles

- **WHEN** tracking observes Kimi `2.1.1` or Claude `2.1.296`, or historical replay / forced legacy tracking observes Codex `0.162.1` or later
- **THEN** it selects the matching profile
- **AND THEN** detector provenance reports that profile version

#### Scenario: Old Kimi recording cannot qualify current support

- **WHEN** only a Kimi recording from below the current 2.1.1 support floor exists for a detector rule
- **THEN** that recording does not qualify the maintained minimum-only Kimi profile
- **AND THEN** qualification requires labeled evidence at or above the current floor

### Requirement: Managed observers use the qualified detector for parsed terminal state

For a parser-backed managed TUI with a version-qualified profile, Houmao SHALL apply the same detector eligibility and select the same profile across local manager inspection, gateway observation, and passive observation. Qualification SHALL use version evidence for the recorded managed runtime.

#### Scenario: A qualified version produces consistent parsed state

- **WHEN** maintained observers evaluate the same supported managed TUI version and terminal evidence
- **THEN** they use the profile selected for that version and identify its provenance in parsed diagnostics

#### Scenario: Version evidence does not qualify a parser

- **WHEN** managed version evidence is missing, unparseable, or outside the qualified range and profile resolution requires a qualified version
- **THEN** each maintained observer reports `unsupported_tool_version` through its existing diagnostics
- **AND THEN** it leaves the parsed terminal surface unavailable

#### Scenario: Structured native observation is independent of terminal qualification

- **WHEN** a managed runtime uses structured native observation, including `hermes_tui` and `codex_app_server_tui`
- **THEN** observer diagnostics continue to derive from native evidence without invoking `codex_tui` detector qualification

## REMOVED Requirements

### Requirement: Codex profile carries code-side qualified-version metadata

**Reason**: Silent resolution of `codex_tui` is retired because Codex TUI state tracking is deprecated in favor of `codex_app_server_tui` and must warn whenever resolved.
**Migration**: Use the default `codex_app_server_tui` backend for ordinary Codex `tui` sessions; `codex_tui` resolution remains available for historical `0.162.1` replay and `HOUMAO_CODEX_LEGACY_TUI_TRACKING`-forced fallback under the added deprecation-warning requirement.

## ADDED Requirements

### Requirement: Deprecated Codex profile carries historical qualification metadata and warns on resolution

Resolving the deprecated `codex_tui` profile SHALL emit an explicit retirement warning indicating that Codex TUI state tracking is superseded by `codex_app_server_tui`, across both the frozen `0.162.1` historical floor and newer versions (including `>=0.170.0`). The registration and resolved profile SHALL retain developer-visible `qualified_through_version = "0.162.1"` and deprecated status metadata.

#### Scenario: Codex profile resolution emits a retirement warning

- **WHEN** the tracker resolves app `codex_tui` with observed version `0.162.1` or `0.173.0`
- **THEN** resolution selects the retained deprecated `codex_tui` `0.162.x` profile and emits a retirement warning
- **AND THEN** developer-visible profile metadata records `qualified_through_version = "0.162.1"` and marks the profile as deprecated
