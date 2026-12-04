# Spec Delta

## ADDED Requirements

### Requirement: Fixture Private Writes Preserve Non-Root Ancestor Traversal

Fixture private-directory and atomic-write helpers SHALL reject symlinks, foreign ownership, and group/other read or write bits (`0o066`), while preserving existing traverse-only bits (`0o011`) on shared ancestor directories such as `run_dir` prepared for non-root native identities. Dedicated secret, credential-store, and diagnostic leaf subdirectories SHALL remain strictly `0o700`, and written private files SHALL remain `0o600`.

#### Scenario: Run-Metadata and Diagnostic Writes Do Not Strip `0o711` From `run_dir`

- **WHEN** a root-owned fixture `run_dir` has mode `0o711` so a non-root native child can traverse into `runtime/homes/` and `runtime/native-dispatch/`
- **AND WHEN** the fixture writes `run.json`, `report.json`, or a manager failure diagnostic
- **THEN** `run_dir` retains mode `0o711` (no group/other read or write bits added and no execute bits removed)
- **AND THEN** the diagnostic leaf directory `run_dir/diagnostics/` has mode `0o700` and the written files have mode `0o600`

#### Scenario: Auth Store Directories Remain Strictly `0o700`

- **WHEN** fixture auth helpers create or update directories under the external credential store
- **THEN** those credential directories retain mode `0o700` without granting group or other traverse access

### Requirement: Fixture Manager Invocation Handles Explicit Help Without JSON Decode Failure

When a fixture manager invocation runs a `houmao-mgr` command that requests explicit help (`--help` or `-h`) and exits with code `0`, the fixture helper SHALL recognize the plain-text Click help output and return a structured help result instead of failing JSON decoding with a generic structured-output error.

#### Scenario: Help Subcommand Succeeds Through Fixture Manager Wrapper

- **WHEN** a caller invokes the fixture manager wrapper with `["agents", "self", "email", "list", "--help"]`
- **THEN** the wrapper exits cleanly and returns a structured object containing the plain-text Click usage output and command path
- **AND THEN** it does not raise a structured-output decode error or create a failure diagnostic file

### Requirement: DeepSeek Fixture Templates and Verification Support 56k Output Budgets

Houmao's explicit DSH `max_output_tokens` configuration requirement SHALL remain enforced without hidden model-specific defaults. Repository DeepSeek DSH fixture templates and examples SHALL demonstrate a `57344` (`56 * 1024`) `max_output_tokens` configuration (within a compatible `context_window`), and automated verification SHALL cover DSH configuration, Web control, and journal usage ingestion with `57344`-token outputs.

#### Scenario: DeepSeek DSH Configuration Accepts 57344 Max Output Tokens

- **WHEN** a caller prepares a DSH fixture or tool-params configuration with `context_window: 131072` (or `128000`) and `max_output_tokens: 57344`
- **THEN** configuration validation and home preparation project `57344` cleanly to the native DSH provider configuration without truncation or artificial lower caps

#### Scenario: DSH Journal Ingestion Handles Large Single-Step 56k-Token Output Rows

- **WHEN** a DSH session journal commits a single assistant message representing a ~56k-token reasoning and text step
- **THEN** Houmao's DSH usage and Web evidence parsers ingest the row cleanly without exceeding row-size bounds

## MODIFIED Requirements

### Requirement: Manager Fixture Failures Identify Private Diagnostics

When a manager command fails during fixture operation, the fixture SHALL store its redacted owner-private diagnostic file inside a dedicated `0o700` `diagnostics/` subdirectory of the run directory so shared ancestor directories retain their existing traversal permissions, and SHALL report its exit status and exact diagnostic path when saved. Public errors SHALL omit raw command arguments, prompt content, credentials, and raw provider diagnostics.

#### Scenario: A Manager Prompt Fails

- **WHEN** the manager returns a failure for a fixture prompt
- **THEN** fixture error output retains its structured error message and includes the manager exit code and exact saved diagnostic path under `<run_dir>/diagnostics/`
- **AND THEN** `<run_dir>/diagnostics/` has mode `0o700`, the diagnostic file has mode `0o600` with redacted credential values, and `<run_dir>` retains any existing `0o711` traversal bits

#### Scenario: The Initial Prompt Fails After Birth

- **WHEN** a manager fixture captures a verified launch identity and its initial prompt fails
- **THEN** the failure retains that identity for scoped cleanup and reports the prompt diagnostic
- **AND THEN** prompt output cannot replace the captured launch authority
