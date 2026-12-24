# Spec Delta

## MODIFIED Requirements

### Requirement: Managed Reference Examples Match Installed Discovery

The CLI and gateway reference SHALL publish the canonical managed operation map with target type, actual parameter names, return class and one minimal example. Help, example transcripts, notice templates and installed clients SHALL agree on full-read, preview and status-only results.

#### Scenario: A Reader Looks Up a Managed Chat Message

- **WHEN** a reader opens the manager or gateway reference
- **THEN** the examples show `preview HANDLE` and explicit `get-body HANDLE`, the 50-code-point limit, `preview_truncated`, and the MD5 of all original UTF-8 bytes
- **AND** the reference shows saving exact content with stdout redirection and a status-only reply using the same handle

#### Scenario: A Reader Needs the Right URL

- **WHEN** the reader compares endpoint discovery, a verified gateway base, and a complete instance operation URL
- **THEN** the reference demonstrates the distinction using a named instance and a path-prefixed HTTPS base
- **AND** it gives an exact correction for a pasted plugin URL and distinguishes the agent gateway base, a profile's CCCC gateway endpoint and the service's private daemon socket

#### Scenario: A Reader Checks Gateway Mode and Component Ownership

- **WHEN** a reader opens the CLI or gateway reference to learn what belongs in `houmao-mgr` versus `agent-gateway`
- **THEN** the reference documents the Host Control Plane, Gateway Runtime, and Barebone One-Off Client boundary, states that managed launches start a permanent gateway by default (`--no-gateway` opts into barebone), documents that a dead gateway means a dead agent with persisted-artifact-only inspection and `restart` recovery, and omits live `gateway attach` and `gateway detach`

#### Scenario: A Reader Finds the Optional CCCC Package

- **WHEN** a reader opens the installed command map or examples for CCCC (formerly distributed as an optional `houmao-cccc` package)
- **THEN** the reference states that `houmao-cccc`, `houmao-cccc-gateway`, and the `cccc` plugin ship inside the core `Houmao` distribution (`uv tool install houmao`) and demonstrates `houmao-mgr agents self chat` and `houmao-mgr agents self cccc-mail` on a live selected gateway
- **AND** it names `houmao-cccc-gateway` as the required shared service and documents the standalone profile workflow without requiring an agent gateway or a second wheel
- **AND** it distinguishes scheduled managed pull, explicit inbox lookup, `mark-read` and native Mail cursor advancement with a separate receipt lookup

#### Scenario: A Reader Sends Without an Agent Gateway

- **WHEN** a reader follows the standalone example from a fresh installation
- **THEN** the guide shows private profile selection, `houmao-cccc --profile researcher chat send --to reviewer --text TEXT`, `chat inbox`, `chat get-body HANDLE`, `chat reply HANDLE --text TEXT`, `chat mark-read HANDLE` and `chat progress HANDLE`
- **AND** the same profile can use `chat reconcile OP`, `mail peek`, `mail consume` and `mail receipt OP` without a running Houmao agent, direct CCCC access or managed notifications

#### Scenario: An Operator Migrates a Direct Profile

- **WHEN** a reader looks up `--direct-profile`, `chat pull` or direct batch acknowledgment
- **THEN** the guide explains fresh service enrollment, `--profile NAME`, explicit inbox reads and individual acknowledgments
- **AND** it warns against reusing receiver grants or a CCCC Web URL, and describes failure without automatic switching between profiles and managed commands
