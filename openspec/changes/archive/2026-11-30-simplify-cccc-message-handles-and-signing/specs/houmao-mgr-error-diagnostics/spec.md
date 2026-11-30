# Spec Delta

## ADDED Requirements

### Requirement: Maintained Command Help Is Available Before Target Resolution

A maintained `houmao-mgr` command or group SHALL serve explicit help for its actual path offline before requiring a target selector, identity, signer, project initialization, or live service. Execution SHALL still validate every selector and permission required by the selected command.

#### Scenario: An Agent Discovers a Nested Operation

- **WHEN** the agent runs `houmao-mgr agents single access request --help` without a selected agent, registry, or reachable gateway
- **THEN** it receives exit status zero and the request command’s arguments, scoped options, and applicable parent selector guidance
- **AND** the invocation performs no target lookup, signing, connection, or mutation

#### Scenario: An Agent Executes the Operation Without a Target

- **WHEN** the agent actually invokes the single-agent operation without a required selector
- **THEN** it receives a nonzero actionable usage error identifying the selector requirement

### Requirement: Machine-Readable Usage Failures Identify the Next Command

In JSON print mode a maintained manager invocation that fails argument parsing or usage validation SHALL emit exactly one JSON error document on stderr, leave stdout empty, and exit nonzero. It SHALL identify a stable error code, the deepest recognized command path, a safely identifiable argument or option, and a valid help command. Plain and fancy modes SHALL retain human-readable errors.

#### Scenario: An Agent Mistypes a Gateway Subcommand

- **WHEN** the agent runs `houmao-mgr --print-json agents self gateway no-such-command`
- **THEN** it receives a JSON usage error pointing to `houmao-mgr agents self gateway --help` and no human usage banner

#### Scenario: An Invalid Option Contains Sensitive Input

- **WHEN** an unrecognized option includes a private value or a malformed positional argument could be sensitive
- **THEN** the diagnostic names the recognized command and safe option or argument label where possible, omits submitted values and raw argv, and suggests a help command for that path

#### Scenario: A Usage Failure Precedes the Leaf Callback

- **WHEN** a required option is missing or a parent selector is ambiguous and JSON output was selected explicitly or by the supported environment setting
- **THEN** the same parseable error contract applies before service or credential access
