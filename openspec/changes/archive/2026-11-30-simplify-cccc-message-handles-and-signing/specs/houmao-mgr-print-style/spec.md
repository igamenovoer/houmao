# Spec Delta

## MODIFIED Requirements

### Requirement: Print style is selected via `--print-plain`, `--print-json`, or `--print-fancy` flags on the root group
The root group SHALL advertise `--print-plain`, `--print-json`, and `--print-fancy` in help. A style flag before the command or after the leaf SHALL select one invocation-wide style, including for parse-time usage failures. If several style flags are supplied, the last one SHALL win.

#### Scenario: Flags appear in root help
- **WHEN** an operator runs `houmao-mgr --help`
- **THEN** the help output lists `--print-plain`, `--print-json`, and `--print-fancy` as options

#### Scenario: Flag controls output of a subcommand
- **WHEN** an operator runs `houmao-mgr --print-json agents self gateway status`
- **THEN** the `agents self gateway status` output is JSON-formatted

#### Scenario: Flag works when placed after the subcommand
- **WHEN** an operator runs `houmao-mgr agents self gateway status --print-json`
- **THEN** the `agents self gateway status` output is JSON-formatted
- **AND THEN** the behavior is identical to placing the flag before the subcommand

#### Scenario: A Trailing Flag Selects the Parser Error Format

- **WHEN** an agent invokes a maintained leaf with an unsupported option and a trailing standalone `--print-json`
- **THEN** the usage failure uses JSON in the same way as a leading `--print-json`

#### Scenario: Literal Data Resembles a Print Flag

- **WHEN** a print-style token is an option value or a literal argument after the option terminator `--`
- **THEN** the CLI preserves the literal as command input and the selected output style follows the actual style options and environment
