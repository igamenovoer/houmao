# Spec Delta

## MODIFIED Requirements

### Requirement: houmao-mgr reference documents all command groups

The `houmao-mgr` reference SHALL describe the public command tree, scoped agent targeting, and the nested operations supported by the CLI.

#### Scenario: Reader Locates Public Manager Commands

- **WHEN** a reader opens the `houmao-mgr` reference
- **THEN** the page covers `admin`, `agents`, `internals`, `mailbox`, `project`, and `system-skills`, with subcommand summaries drawn from `srv_ctrl/commands/` docstrings, Click decorators, and live help
- **AND THEN** it omits top-level `credentials`, `brains`, and `server` as maintained surfaces
- **AND THEN** it presents `agents` with explicit `global`, `single`, `self`, and `external` scopes and omits unscoped action paths such as `agents launch`, `agents email`, and `agents gateway`
- **AND THEN** inline coverage or dedicated links make the major nested managed-agent, project, and internal families discoverable
- **AND THEN** project and utility coverage includes `project --project-dir`, `project agents`, `project credentials`, `project`, `project mailbox`, `admin cleanup`, `internals native-agent credentials`, and `internals native-agent brain build`, with a dedicated link to `docs/reference/cli/internals.md` for `internals graph`

#### Scenario: Reader Chooses Global or Selected-Agent Control

- **WHEN** a reader looks up the `global` or `single` scope
- **THEN** the reference lists `agents global list` for registry operations on zero or multiple local agents, without `--agent-id` or `--agent-name`
- **AND THEN** each `single` operation uses the group-level `--agent-id <id>` or `--agent-name <name>` selector, without current-session fallback
- **AND THEN** selected-agent coverage includes `state`, `prompt`, `stop`, `interrupt`, `relaunch`, `turn`, `gateway`, `mail`, `mailbox`, `memory`, and `cleanup`
- **AND THEN** the reference explains that selected-agent relaunch can revive stopped relaunchable records and recover degraded or stale active records where supported

#### Scenario: Reader Chooses Current-Session Control

- **WHEN** a reader looks up `agents self`
- **THEN** the reference explains that `agents self` requires the caller's verified managed runtime
- **AND THEN** `self` operations target the current managed runtime and omit `--agent-id`, `--agent-name`, and `--current-session`
- **AND THEN** the documented current-session commands include `identity`, `state`, `prompt`, `interrupt`, `relaunch`, `turn`, `gateway`, `mail`, `mailbox`, and `memory`
- **AND THEN** the reference confines `self relaunch` to refreshing the active tmux-backed surface and assigns stopped-record revival and degraded or stale recovery to `single relaunch` with an explicit selector
- **AND THEN** the reference omits `self stop` and `self cleanup` as maintained public paths

#### Scenario: Reader Uses an External Reference

- **WHEN** a reader looks up `agents external`
- **THEN** the reference covers `register`, `list`, `get`, `verify`, and `remove`
- **AND THEN** it explains that these commands store remotely owned or communication-only references in the shared registry and that the local manager has no lifecycle control over them

#### Scenario: Reader Looks up Scoped Mail and Gateway Operations

- **WHEN** a reader looks up managed-agent mail or gateway operations
- **THEN** the reference covers `resolve-live`, `status`, `list`, `peek`, `read`, `send`, `post`, `reply`, `mark`, `move`, and `archive` for scoped mail
- **AND THEN** mail coverage explains `single` and `self` selectors, the structured `resolve-live` mailbox binding and optional `gateway.base_url`, the absence of mailbox shell exports, and how to distinguish verified execution from non-authoritative TUI submission
- **AND THEN** full option tables and descriptions cover maintained single and self paths for `tui state|history|watch|note-prompt`, `mail-notifier status|enable|disable`, and `reminders list|get|create|set|remove`

#### Scenario: Reader Looks up Native Build and Claude Auth Options

- **WHEN** a reader looks up native brain building or Claude specialist credentials
- **THEN** the brain-build table lists live flags including `--preset`, `--setup`, and `--auth` while supported, and omits `--recipe`, `--config-profile`, and `--cred-profile`
- **AND THEN** the Claude specialist path lists `--claude-auth-token`, `--claude-oauth-token`, and `--claude-config-dir`, while `project credentials claude` and `internals native-agent credentials claude` list `--auth-token`, `--oauth-token`, and `--config-dir`
- **AND THEN** the reference confirms that both flag sets have the same credential semantics

#### Scenario: Reader finds current public command groups

- **WHEN** a reader looks up `houmao-mgr`
- **THEN** they find documented public subcommands for `agents`, `internals`, `mailbox`, `project`, `system-skills`, and `admin`
- **AND THEN** they do not find top-level `credentials`, top-level `brains`, or `server` documented as maintained public manager command groups
- **AND THEN** the CLI reference does not present removed or outdated project group names as the supported public project surface

#### Scenario: Reader sees explicit agents scopes

- **WHEN** a reader opens the `houmao-mgr agents` reference
- **THEN** the page presents `agents global`, `agents single`, `agents self`, and `agents external` as the maintained agent scopes
- **AND THEN** it does not present direct root-level `agents launch`, `agents gateway`, `agents email`, or `agents turn` as maintained public paths

#### Scenario: Reader sees agents scope cardinality rules

- **WHEN** a reader opens the `houmao-mgr agents` reference
- **THEN** the page explains that `agents global` is for zero-or-many local managed-agent operations, `agents single` is for exactly one explicitly selected local managed agent, and `agents self` is for the caller's one verified current managed agent
- **AND THEN** the page explains that `agents external` manages external-agent registry/reference onboarding without local lifecycle authority

#### Scenario: Reader can discover internal brain and credential command families

- **WHEN** a reader looks up `houmao-mgr` command groups in the CLI reference
- **THEN** they find an `internals` section that points to `docs/reference/cli/internals.md`
- **AND THEN** that internals reference documents direct native-agent credentials and brain build commands

#### Scenario: Reader can discover nested managed-agent and project command families

- **WHEN** a reader needs details for `agents global list`, `agents single gateway`, `agents single turn`, `agents single email`, `agents self relaunch`, `agents self gateway`, `agents self email`, `agents self turn`, `agents external register`, `project agents`, `project credentials`, `project`, `project mailbox`, or `admin cleanup`
- **THEN** the CLI reference provides a direct path to formal reference coverage for those nested families
- **AND THEN** the reader does not need to reconstruct those command surfaces only from source code or scattered prose pages

#### Scenario: Reader sees single versus self authority boundary

- **WHEN** a reader looks up selected-agent lifecycle commands such as `stop` or `relaunch`
- **THEN** the CLI reference shows them under `houmao-mgr agents single --agent-id <id> ...` and `houmao-mgr agents single --agent-name <name> ...`
- **AND THEN** it explains that `houmao-mgr agents self relaunch` is current-session active refresh only, not selected-agent stopped/degraded recovery
- **AND THEN** it does not present `houmao-mgr agents self stop` or `houmao-mgr agents self cleanup` as maintained public paths

#### Scenario: Reader can find explicit single and self mail targeting rules

- **WHEN** a reader looks up managed-agent mail commands
- **THEN** the CLI reference documents `resolve-live`, `list`, `read`, `archive`, and the other mailbox follow-up commands in the single and self mail families
- **AND THEN** the reader can see that `agents single email` uses a group-level explicit selector while `agents self email` uses the verified current runtime, including supported detached Hermes tools
- **AND THEN** the page explains that `resolve-live` returns structured mailbox data rather than mailbox-specific shell export

#### Scenario: Reader can find managed-agent mail result-strength guidance

- **WHEN** a reader looks up managed-agent email result behavior
- **THEN** the CLI reference explains that `gateway_mode: managed` sessions execute exclusively through their live gateway (failing closed on dead gateway with zero local or TUI fallback) and `gateway_mode: bare` (`--no-gateway`) sessions execute one-off email polling and sending via the shared local mailbox adapter without credential or sandbox isolation
- **AND THEN** the reference omits retired non-authoritative `tui_submission` (`authoritative: false`) fallback

#### Scenario: Reader finds internal brain management commands

- **WHEN** a reader looks up direct brain-build plumbing
- **THEN** they find `houmao-mgr internals native-agent brain build`

#### Scenario: Reader finds correct brain build flag names

- **WHEN** a reader looks up internal native-agent brain-build options in the CLI reference
- **THEN** the options table lists `--preset`, `--setup`, and `--auth` when those inputs remain part of the internal build contract
- **AND THEN** the table does NOT list `--recipe`, `--config-profile`, or `--cred-profile`

#### Scenario: Example commands in paired reference docs use current flag names

- **WHEN** a reader copies a direct brain-build example command from any docs page
- **THEN** the command uses the internal native-agent path and current flag names
- **AND THEN** the command does not fail with an unrecognized option error

#### Scenario: Reader finds gateway tui and mail-notifier subgroups documented

- **WHEN** a reader looks up managed-agent gateway commands
- **THEN** the CLI reference includes `tui state`, `tui history`, `tui watch`, `tui note-prompt` with option tables
- **AND THEN** the CLI reference includes `mail-notifier status`, `mail-notifier enable`, `mail-notifier disable` with option tables

#### Scenario: Reader sees correct Claude auth flag-name distinction

- **WHEN** a reader looks up Claude credential lanes in the `houmao-mgr` reference
- **THEN** the page shows that `project credentials claude` and `internals native-agent credentials claude` use `--auth-token`, `--oauth-token`, `--config-dir`
- **AND THEN** the page shows that `project specialist create --tool claude` uses `--claude-auth-token`, `--claude-oauth-token`, `--claude-config-dir`
- **AND THEN** the page states that both surfaces accept the same credential semantics

#### Scenario: A Hermes Tool Uses Self Commands Outside Tmux

- **WHEN** a reader looks up `agents self identity` or self mail from a Hermes service or TUI tool
- **THEN** the reference explains that Houmao verifies the tool against its current managed Hermes daemon
- **AND THEN** the reference distinguishes daemon-backed self commands from terminal operations that require a live owning surface

### Requirement: CLI reference documents headless execution overrides on all supported prompt surfaces

The CLI reference SHALL document headless per-turn execution overrides and support boundaries on the scoped `control prompt` operation. Its examples SHALL identify the dispatch policy and native turn evidence.

#### Scenario: Reader Finds Headless Overrides

- **WHEN** a reader opens `docs/reference/cli/houmao-mgr.md` or its scoped turn and gateway child pages
- **THEN** the reference covers both `agents single` and `agents self` paths for `control prompt` with supported immediate and queued dispatch
- **AND THEN** each path documents `--model TEXT` for a headless model override and `--reasoning-level INTEGER` as a preset index for the selected tool and model
- **AND THEN** the options affect exactly the submitted request, with no mutation of launch profiles, recipes, specialists, manifests, stored project profiles, or live session defaults
- **AND THEN** the reference describes explicit rejection for TUI-backed prompt routes

#### Scenario: Reader Interprets a Reasoning Preset

- **WHEN** a reader chooses a reasoning level or supplies only part of an override
- **THEN** the reference explains that each resolved tool and model has its own preset ladder, with positive overflow saturating to its highest maintained Houmao preset
- **AND THEN** partial overrides merge with launch-resolved defaults through the shared headless resolution helper and preserve unspecified fields
- **AND THEN** Gemini presets may set multiple native values together
- **AND THEN** the reference directs readers who need finer native control to omit `--reasoning-level` and use the native tool's config or environment

#### Scenario: Reader finds headless overrides on scoped agents prompt

- **WHEN** a reader opens the scoped `agents single ... control prompt` or `agents self control prompt` coverage inside `docs/reference/cli/houmao-mgr.md`
- **THEN** the page documents `--model` and `--reasoning-level` as supported options
- **AND THEN** the page states that those overrides apply to exactly the submitted prompt and never rewrite persistent launch-resolved state

#### Scenario: Reader finds headless overrides on scoped agents turn submit

- **WHEN** a reader opens the scoped the headless turn-reference and persisted-output coverage for scoped `control prompt`
- **THEN** the page documents `--model` and `--reasoning-level` as request-scoped overrides
- **AND THEN** the page explains that those overrides apply only to the submitted turn

#### Scenario: Reader finds headless overrides on scoped agents gateway prompt

- **WHEN** a reader opens the scoped `agents single ... control prompt` or `agents self control prompt` coverage
- **THEN** the page documents `--model` and `--reasoning-level` as request-scoped overrides
- **AND THEN** the page explains that the overrides apply to exactly the addressed gateway prompt submission, including when that submission is queued through `submit_prompt`

#### Scenario: Reader understands TUI-target rejection

- **WHEN** a reader looks up any of the three supported prompt surfaces
- **THEN** the reference states that supplying `--model` or `--reasoning-level` for a TUI-backed target results in a clear failure rather than a silent drop
- **AND THEN** the reference does not suggest that TUI-backed sessions can be retargeted to a different model through these flags

#### Scenario: Reader finds Gemini preset guidance and native-control escape hatch

- **WHEN** a reader looks up reasoning-level documentation for Gemini-backed launch or prompt submission
- **THEN** the reference explains that Gemini reasoning levels are Houmao-maintained presets that may map to multiple native Gemini settings together
- **AND THEN** the reference explains that operators needing finer Gemini-native control should omit Houmao reasoning-level and manage native config or env directly

### Requirement: CLI reference documents revised scoped `agents ... mail` lifecycle commands

The CLI reference SHALL document scoped mail discovery, processing, completion, and result authority. It SHALL describe lifecycle commands according to the selected mailbox binding's capabilities and the caller's authority. On protected bindings it SHALL direct readers to independently authorized owner archive for successfully processed mail.

#### Scenario: Reader Finds Scoped Mail Commands

- **WHEN** a reader opens the `agents single ... email` or `agents self email` reference
- **THEN** the page covers `resolve-live`, `status`, `list`, `peek`, `read`, `send`, `post`, `reply`, `mark`, `move`, and `archive` and identifies the applicable binding and authority for each
- **AND THEN** it explains explicit selection and self selection through the owning managed tmux session or a verified detached Hermes daemon
- **AND THEN** it describes `resolve-live` structured output with a mailbox binding and optional `gateway.base_url`, without mailbox-specific shell exports

#### Scenario: Reader Processes Mail

- **WHEN** a reader follows the current mailbox lifecycle
- **THEN** the page distinguishes listing, peeking, and reading, and explains that replying or acknowledging marks mail answered while leaving it open
- **AND THEN** it describes archive as the completion action through the applicable authorized path and omits `check`, `mark-read`, and retired `tui_submission` fallback as current lifecycle steps
- **AND THEN** it states that gatewayed sessions fail closed when the gateway is dead and barebone (`--no-gateway`) sessions use one-off shared-adapter polling/sending without credential isolation

#### Scenario: Reader can find archive and move commands

- **WHEN** a reader looks up `houmao-mgr agents single ... email` or `houmao-mgr agents self email`
- **THEN** the CLI reference documents `archive` and `move` for bindings and callers that authorize them
- **AND THEN** the reader can tell that successfully processed mail on a protected binding needs independently authorized owner archive through the backend

#### Scenario: Reader understands peek versus read

- **WHEN** a reader looks up mailbox message inspection commands
- **THEN** the CLI reference explains that `peek` leaves read state unchanged
- **AND THEN** it explains that `read` returns the message and marks it read

### Requirement: CLI reference documents external managed-agent imports

The CLI reference SHALL document registering and using communication-only agents through `houmao-mgr agents external`.

#### Scenario: Reader Registers and Targets an External Agent

- **WHEN** a reader looks up external managed-agent imports
- **THEN** the reference covers `register`, `list`, `get`, `verify`, and `remove`
- **AND THEN** it lists required registration flags `--name`, `--api-base-url`, and `--agent-ref`, gateway expectation flags, and local selector behavior
- **AND THEN** it distinguishes imported communication-only agents from local lifecycle-managed agents and identifies supported normal commands and rejected lifecycle or raw local-control commands

#### Scenario: Reader Exposes a Remote Passive-Server URL

- **WHEN** a reader sets up remote connectivity for an external agent
- **THEN** the reference limits exposure to trusted channels such as SSH forwarding, VPN, Tailscale, or a secured reverse proxy until authenticated remote transport is available

#### Scenario: Reader can register a remote Houmao agent from CLI docs

- **WHEN** a reader looks up `houmao-mgr agents external`
- **THEN** the CLI reference shows the registration command form with `--name`, `--api-base-url`, and `--agent-ref`
- **AND THEN** it explains that the remote URL must be a reachable maintained `houmao-passive-server`

#### Scenario: Reader sees supported external target operations

- **WHEN** a reader checks external-agent command support in the CLI reference
- **THEN** the page lists communication-safe commands such as list, state, `control prompt`, `control interrupt`, `work submit`, gateway status, and supported pair-backed email operations targeting live gatewayed agents
- **AND THEN** it lists rejected local lifecycle or raw local-control operations such as stop, relaunch, cleanup, and gateway send-keys, and omits retired `gateway attach` and `gateway detach`

#### Scenario: Reader sees secure exposure guidance

- **WHEN** a reader copies an example using `--api-base-url`
- **THEN** the surrounding documentation warns against exposing an unauthenticated passive-server on a public network
- **AND THEN** it recommends trusted-channel deployment options for remote access

### Requirement: CLI reference documents agents scoped migration examples

The CLI reference SHALL map removed ambiguous `houmao-mgr agents` paths to maintained scoped commands in migration examples where a replacement exists.

#### Scenario: Reader Migrates Registry and Explicit Targets

- **WHEN** a reader migrates listing or commands with an explicit agent selector
- **THEN** the examples map `houmao-mgr agents list` to `houmao-mgr agents global list`
- **AND THEN** they map `houmao-mgr agents stop --agent-id <id>` to `houmao-mgr agents single --agent-id <id> stop` and `houmao-mgr agents prompt --agent-name <name>` to `houmao-mgr agents single --agent-name <name> control prompt`
- **AND THEN** they map `houmao-mgr agents gateway prompt --agent-id <id>` to `houmao-mgr agents single --agent-id <id> control prompt`
- **AND THEN** they show `houmao-mgr agents external register ...` as the direct external-reference path and `houmao-mgr project [--project-dir <dir>] agents launch --profile <name>` for project-profile launches

#### Scenario: Reader Migrates Current-Session Commands

- **WHEN** a reader migrates an implicit current-session command
- **THEN** the examples map `houmao-mgr agents prompt --prompt <text>` to `houmao-mgr agents self control prompt --text <text>`, `houmao-mgr agents interrupt` to `houmao-mgr agents self control interrupt`, and `houmao-mgr agents relaunch` to `houmao-mgr agents self relaunch`
- **AND THEN** they map `houmao-mgr agents gateway prompt` to `houmao-mgr agents self control prompt` and the retired `houmao-mgr agents mail read --message-ref <ref>` to `houmao-mgr agents self email read --message-ref <ref>`

#### Scenario: Reader sees migration table for scoped agents commands

- **WHEN** a reader upgrades from the former agent command tree
- **THEN** the migration table maps legacy gateway or transport-neutral prompt and headless submission spellings to scoped `control prompt`, old work `request` to `work submit`, and ordinary `mail` to `email`
- **AND** the table labels legacy examples as migration inputs and directs live execution to the canonical command

#### Scenario: Reader Upgrades With a Joined Session

- **WHEN** a reader previously used `houmao-mgr agents self join`
- **THEN** the reference identifies TUI and headless adoption as retired and points to managed project launch for a new agent
- **AND THEN** it advises winding down the existing Houmao management and its gateway with the release that owns the joined session before upgrading
- **AND THEN** it explains that the upgrade preserves the manually started process and its files

### Requirement: CLI reference documents gateway prompt admission policies

The manager reference SHALL document the supported admission policies for self and selected-agent `control prompt`.

#### Scenario: Reader Selects a Gateway Admission Policy

- **WHEN** a reader consults `agents single ... control prompt` or `agents self control prompt`
- **THEN** the reference lists `--admission-policy ready-only|if-no-pending|always` and explains the readiness and pending-input rules for each value
- **AND THEN** it describes conservative handling of `pending_input=unknown`, observational behavior during concurrent submissions before a TUI repaint, and the TUI-only scope of non-default policies
- **AND THEN** it omits `--force` from syntax, option tables, examples, aliases, and migration shims

#### Scenario: Reader can choose the policy from the CLI reference

- **WHEN** a reader opens the scoped gateway prompt command reference
- **THEN** the option table defines ready-only, if-no-pending, and always in terms of tracked readiness and provider-native pending input
- **AND THEN** the examples show the current `--admission-policy` syntax

#### Scenario: Reference explains observational concurrency

- **WHEN** a reader looks up whether if-no-pending reserves an empty queue slot
- **THEN** the CLI reference states that each call evaluates the latest observation independently
- **AND THEN** it explains that two calls may both submit before the provider TUI repaints

#### Scenario: Removed force option is absent from current docs

- **WHEN** a reader reviews gateway prompt syntax after the breaking change
- **THEN** current command tables and examples do not include `--force`
- **AND THEN** no documentation claims that a compatibility alias remains

## ADDED Requirements

### Requirement: Managed Reference Examples Match Installed Discovery

The CLI and gateway reference SHALL publish the canonical managed operation map with target type, actual parameter names, return class and one minimal example. Help, example transcripts, notice templates and installed clients SHALL agree on full-read, preview and status-only results.

#### Scenario: A Reader Looks Up a Managed Chat Message

- **WHEN** a reader opens the manager or gateway reference
- **THEN** the examples show `preview HANDLE` and explicit `get-body HANDLE`, the 50-code-point limit, `preview_truncated`, and the MD5 of all original UTF-8 bytes
- **AND** the reference shows saving exact content with stdout redirection and a status-only reply using the same handle

#### Scenario: A Reader Needs the Right URL

- **WHEN** the reader compares endpoint discovery, a verified gateway base, and a complete instance operation URL
- **THEN** the reference demonstrates the distinction using a named instance and a path-prefixed HTTPS base
- **AND** it distinguishes CCCC’s direct profile from managed use and gives an exact correction for a pasted plugin URL

#### Scenario: A Reader Checks Gateway Mode and Component Ownership

- **WHEN** a reader opens the CLI or gateway reference to learn what belongs in `houmao-mgr` versus `agent-gateway`
- **THEN** the reference documents the Host Control Plane, Gateway Runtime, and Barebone One-Off Client boundary, states that managed launches start a permanent gateway by default (`--no-gateway` opts into barebone), documents that a dead gateway means a dead agent with persisted-artifact-only inspection and `relaunch` recovery, and omits live `gateway attach` and `gateway detach`
