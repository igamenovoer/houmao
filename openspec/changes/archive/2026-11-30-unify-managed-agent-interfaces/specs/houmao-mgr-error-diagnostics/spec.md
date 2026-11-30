# Spec Delta

## MODIFIED Requirements

### Requirement: Maintained Command Help Is Available Before Target Resolution

A maintained `houmao-mgr` command or group SHALL serve explicit help for its actual path offline before requiring a target selector, identity, signer, project initialization, or live service. Execution SHALL still validate every selector and permission required by the selected command.

#### Scenario: An Agent Discovers a Nested Operation

- **WHEN** an agent runs `houmao-mgr agents single work submit --help` without a selected agent, registry, signer or live service
- **THEN** it receives exit zero, the required text option, the inherited target selectors, a minimal invocation, and the meaning of queue acceptance
- **AND** discovery performs no target lookup or mutation

#### Scenario: An Agent Executes the Operation Without a Target

- **WHEN** the agent actually invokes the single-agent operation without a required selector
- **THEN** it receives a nonzero actionable usage error identifying the selector requirement

### Requirement: Machine-Readable Usage Failures Identify the Next Command

A maintained usage failure in JSON mode SHALL exit nonzero with empty stdout and one error object on stderr. It SHALL identify the stable classification, deepest recognized command, safe parameter, leaf help, and a specific correction when known. When a mutation is involved it SHALL report dispatch outcome and the next safe action. HTTP errors SHALL express the same correction using typed wire fields. Plain and fancy output SHALL remain actionable.

#### Scenario: An Agent Mistypes a Gateway Subcommand

- **WHEN** the agent runs `houmao-mgr --print-json agents self gateway no-such-command`
- **THEN** it receives a JSON usage error pointing to `houmao-mgr agents self gateway --help` and no human usage banner

#### Scenario: An Invalid Option Contains Sensitive Input

- **WHEN** an unrecognized option includes a private value or a malformed positional argument could be sensitive
- **THEN** the diagnostic names the recognized command and safe option or argument label where possible, omits submitted values and raw argv, and suggests a help command for that path

#### Scenario: A Usage Failure Precedes the Leaf Callback

- **WHEN** a required option is missing or a parent selector is ambiguous and JSON output was selected explicitly or by the supported environment setting
- **THEN** the same parseable error contract applies before service or credential access

## ADDED Requirements

### Requirement: A Known Mistake Points to One Usable Correction

Managed CLI and HTTP errors SHALL identify the operation, recognized field, applicable legal choice or example, and one safe next action. Errors SHALL distinguish correcting input, resolving scope, retrying an unchanged definitely-unsent request and reconciling an unknown write. Private or arbitrary argument values SHALL be omitted.

#### Scenario: A Peer Tries to Select Notification Mode on Send

- **WHEN** the manager receives `chat send --mode notify` with otherwise valid arguments
- **THEN** the error says nothing was sent, tells the peer to omit the mode for an update or use `--request-reply` to request a reply, and names `houmao-mgr agents self chat send --help`
- **AND** the equivalent gateway error identifies the `request_reply` boolean

#### Scenario: The Agent Selects the Wrong Context

- **WHEN** the caller uses managed `chat pull`, applies a native event ID to a managed handle operation, or supplies an unknown Actor
- **THEN** the corresponding correction names managed `chat inbox`, authorized `chat history`, or `chat members`, and no operation dispatches

#### Scenario: An Email Filter Is Misspelled

- **WHEN** a caller tries the historical unread-only option or field on the email list operation
- **THEN** the CLI shows `--read-state unread` and the HTTP response shows `read_state=unread`, without repeating arbitrary keys or values

#### Scenario: The Gateway Response Is Lost After Dispatch

- **WHEN** a CLI caller cannot tell whether its send committed
- **THEN** the response includes the original operation ID, `dispatch_outcome=unknown`, and the exact reconcile command
- **AND** it gives no instruction to submit a fresh send as a correction

#### Scenario: A Managed Agent’s Gateway Is Dead

- **WHEN** a caller invokes a live operation against a `gateway_mode: managed` agent whose gateway process is dead
- **THEN** the diagnostic returns `code=gateway_dead`, reports zero local fallback, and directs the caller to persisted artifact inspection (`state`, `usage`, saved `turn` logs) or `relaunch`

#### Scenario: A Barebone Agent Invokes a Gateway-Only Capability

- **WHEN** a caller invokes `chat`, `cccc-mail`, `work submit` targeting a bare agent, `files`, `memory`, `reminders`, `mail-notifier`, or `gateway send-keys` against a `gateway_mode: bare` agent
- **THEN** the error reports `code=gateway_required`, explains that barebone (`--no-gateway`) agents do not host gateway services or queues, and directs the caller to relaunch without `--no-gateway`

#### Scenario: A Caller Invokes Retired Gateway Attach or Detach

- **WHEN** a caller runs `agents single ... gateway attach` or `gateway detach`
- **THEN** the CLI returns a non-executing migration diagnostic explaining that gateway mode is set permanently at launch (gatewayed by default, `--no-gateway` for barebone) and directing recovery of a dead gateway to `relaunch`
