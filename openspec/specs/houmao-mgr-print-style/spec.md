# houmao-mgr-print-style Specification

## Purpose
Define print-style selection and structured-output rendering for `houmao-mgr`.

## Requirements
### Requirement: `houmao-mgr` supports three print styles — plain, json, and fancy

`houmao-mgr` SHALL support plain (default), JSON and fancy structured output. Structured commands SHALL use their selected renderer and stable machine-readable JSON in JSON mode. An explicit raw-content command SHALL honor the payload’s exact-byte contract in plain and fancy modes and provide its documented wrapper in JSON mode.

#### Scenario: Default output is plain text

- **WHEN** an operator runs `houmao-mgr agents list` without any print style flag or env var
- **THEN** the output is human-readable aligned text
- **AND THEN** the output does NOT contain JSON braces or raw JSON formatting

#### Scenario: JSON output uses stable machine-readable formatting

- **WHEN** an operator runs `houmao-mgr agents list --print-json`
- **THEN** the output is valid JSON with 2-space indent and sorted keys
- **AND THEN** the output is identical in structure to the command's structured payload

#### Scenario: Fancy output uses rich formatting

- **WHEN** an operator runs `houmao-mgr agents list --print-fancy` in a TTY terminal
- **THEN** the output includes rich table formatting with borders and alignment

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

### Requirement: `HOUMAO_CLI_PRINT_STYLE` env var provides persistent print style preference
`houmao-mgr` SHALL read the `HOUMAO_CLI_PRINT_STYLE` environment variable to resolve a persistent print style preference. Valid values SHALL be `plain`, `json`, and `fancy` (case-insensitive).

Explicit CLI flags SHALL override the env var. The env var SHALL override the default (`plain`).

If the env var contains an unrecognized value, `houmao-mgr` SHALL ignore it and fall back to the default `plain` style.

#### Scenario: Env var selects JSON style
- **WHEN** `HOUMAO_CLI_PRINT_STYLE=json` is set
- **AND WHEN** an operator runs `houmao-mgr agents list` without any `--print-*` flag
- **THEN** the output is JSON-formatted

#### Scenario: Explicit flag overrides env var
- **WHEN** `HOUMAO_CLI_PRINT_STYLE=json` is set
- **AND WHEN** an operator runs `houmao-mgr --print-plain agents list`
- **THEN** the output is plain text, not JSON

#### Scenario: Invalid env var value falls back to default
- **WHEN** `HOUMAO_CLI_PRINT_STYLE=xml` is set
- **AND WHEN** an operator runs `houmao-mgr agents list` without any `--print-*` flag
- **THEN** the output is plain text (the default)

### Requirement: Output engine provides generic fallback renderers for all payload shapes
The output engine SHALL provide generic fallback renderers for `plain` and `fancy` modes so that every command produces correct output in all three styles without requiring a curated per-command renderer.

The `json` fallback SHALL serialize the payload with `json.dumps(indent=2, sort_keys=True)`.

The `plain` fallback SHALL render flat dicts as aligned `key: value` lines and list-bearing dicts as a header line followed by column-aligned rows.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The `fancy` fallback SHALL render flat dicts as a `rich.Table` with key-value columns and list-bearing dicts as a `rich.Table` with auto-detected column headers.

Pydantic `BaseModel` instances SHALL be normalized via `.model_dump(mode="json")` before rendering in all modes.

#### Scenario: Unknown payload shape renders without error in plain mode
- **WHEN** a command emits a deeply nested dict payload
- **AND WHEN** the active print style is `plain`
- **THEN** the output renders the top-level keys as aligned `key: value` lines without raising an exception

#### Scenario: Pydantic model renders correctly in all modes
- **WHEN** a command emits a Pydantic `BaseModel` instance
- **THEN** the model is serialized via `.model_dump(mode="json")` before rendering
- **AND THEN** the output is correct in `plain`, `json`, and `fancy` modes

### Requirement: Plain mode does not import `rich`
When the active print style is `plain`, the output engine SHALL NOT import the `rich` library. The `rich.Console` instance SHALL be created lazily only when `fancy` mode is active.

#### Scenario: Plain mode startup does not load rich
- **WHEN** the active print style is `plain`
- **AND WHEN** a command produces output
- **THEN** the `rich` module is NOT imported during that invocation

### Requirement: `emit()` is the central output function
`emit()` SHALL be the primary output dispatch point. `emit()` SHALL accept a payload and optional `plain_renderer` and `fancy_renderer` callables for curated output.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Before `emit()` dispatches to a generic renderer or a curated renderer, it SHALL normalize the payload to the renderer contract. When the payload is a Pydantic `BaseModel`, `emit()` SHALL serialize it via `.model_dump(mode="json")` and SHALL pass the normalized mapping or sequence payload to the selected renderer instead of the raw model instance.

When a curated renderer is provided and the active style matches, `emit()` SHALL call that renderer instead of the generic fallback using the normalized payload.

#### Scenario: emit() with no curated renderer uses generic fallback
- **WHEN** `emit(payload)` is called without curated renderers
- **AND WHEN** the active print style is `plain`
- **THEN** the generic plain fallback renders the normalized payload

#### Scenario: emit() with curated renderer uses it when style matches
- **WHEN** `emit(payload, plain_renderer=my_renderer)` is called
- **AND WHEN** the active print style is `plain`
- **THEN** `my_renderer` is called instead of the generic fallback
- **AND THEN** `my_renderer` receives the normalized payload shape rather than the raw model instance

#### Scenario: curated renderer receives normalized Pydantic model payload
- **WHEN** a command emits a Pydantic `BaseModel` payload
- **AND WHEN** `emit(payload, plain_renderer=my_renderer)` is called
- **AND WHEN** the active print style is `plain`
- **THEN** `my_renderer` receives the `.model_dump(mode="json")` result
- **AND THEN** the command does not print an empty placeholder solely because the curated renderer expected a mapping

#### Scenario: managed-agent list renders populated human-oriented output from model payload
- **WHEN** `houmao-mgr agents list` emits a populated Pydantic model payload
- **AND WHEN** the active print style is `plain`
- **THEN** the curated renderer receives a normalized mapping containing the `agents` collection
- **AND THEN** the command renders managed-agent rows instead of `No managed agents.`

#### Scenario: gateway status renders populated human-oriented output from model payload
- **WHEN** `houmao-mgr agents gateway status` emits a populated Pydantic model payload
- **AND WHEN** the active print style is `plain`
- **THEN** the curated renderer receives a normalized mapping containing the gateway status fields
- **AND THEN** the command renders gateway details instead of `(no gateway status)`

### Requirement: Explicit Full Reads Preserve Exact Output

A successful managed `chat get-body HANDLE` SHALL write only the complete original UTF-8 bytes to plain or fancy stdout. Explicit JSON mode SHALL return a JSON object with the complete `body`, handle and `body_md5`. Output style SHALL never upgrade a status or preview to a body read.

#### Scenario: The Original Text Has No Trailing Newline

- **WHEN** stdout for plain or fancy get-body is redirected to a file
- **THEN** its bytes, including any leading whitespace or embedded CRLF, equal the original and the checksum matches
- **AND** no added trailing newline, ANSI escape, heading or file-path-only result replaces the payload

#### Scenario: A Full Read Fails Midway Through Private Retrieval

- **WHEN** the client loses its source after receiving only a private page of the event
- **THEN** the command exits nonzero with empty stdout and a safe diagnostic on stderr
- **AND** a later authorized get-body can retrieve the immutable content without marking it read
