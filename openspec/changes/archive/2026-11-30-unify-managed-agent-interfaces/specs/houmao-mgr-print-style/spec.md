# Spec Delta

## MODIFIED Requirements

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

## ADDED Requirements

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
