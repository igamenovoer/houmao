# Spec Delta

## ADDED Requirements

### Requirement: Web Interruption Remains Available When Prompt Admission Is Blocked for Reconciliation

For managed Web gateways (`dsh_web` and `kimi_web`), `POST /v1/control/interrupt` SHALL require verified connected Web Host authority rather than `request_admission == "open"`. When `request_admission` is `blocked_reconciliation` and the bound Web Host is connected, the gateway SHALL interrupt any captured active native turn or return an idle interrupt acknowledgement instead of HTTP 503. Disconnected Web Hosts SHALL continue returning HTTP 503.

#### Scenario: Watchdog Interrupts a Reconciliation-Blocked DSH Web Agent

- **WHEN** a DSH Web gateway is in `request_admission = "blocked_reconciliation"` while the bound Web Host remains connected with an active turn
- **AND WHEN** an authorized caller sends `POST /v1/control/interrupt`
- **THEN** the gateway cancels the captured active native turn and returns an accepted or completed interrupt receipt instead of HTTP 503

#### Scenario: Watchdog Interrupts an Idle Reconciliation-Blocked Web Agent

- **WHEN** a Web gateway is in `request_admission = "blocked_reconciliation"` while the bound Web Host is connected with no active turn
- **AND WHEN** an authorized caller sends `POST /v1/control/interrupt`
- **THEN** the gateway returns a clean completed interrupt acknowledgement without returning HTTP 503
- **AND THEN** ordinary prompt admission remains blocked until reconciliation completes

#### Scenario: Disconnected Web Host Still Returns HTTP 503 on Interrupt

- **WHEN** a Web gateway's bound host is disconnected or unavailable
- **AND WHEN** an authorized caller sends `POST /v1/control/interrupt`
- **THEN** the gateway responds with HTTP 503

### Requirement: Explicit Gateway Interruption Pauses Active Reminders by Default

`POST /v1/control/interrupt` SHALL accept an optional boolean `pause_reminders` field defaulting to `true`. When `true`, accepting an explicit interrupt SHALL pause all unpaused gateway-owned in-memory reminders before cancellation settles so overdue reminders cannot launch a replacement turn. Callers MAY pass `pause_reminders: false` to keep reminders armed; paused reminders remain resumable via `PUT /v1/reminders/{reminder_id}`.

#### Scenario: Default Explicit Interrupt Pauses an Overdue Repeating Continuation Reminder

- **WHEN** an active managed session has an unpaused overdue repeating reminder registered in the gateway
- **AND WHEN** an authorized caller sends `POST /v1/control/interrupt` without specifying `pause_reminders`
- **THEN** the gateway pauses the reminder, records reminder-pause audit evidence, and interrupts the active turn
- **AND THEN** when the interrupted turn finishes settling, the paused reminder does not launch a post-interrupt turn

#### Scenario: Caller Explicitly Opts Out of Pausing Reminders on Interrupt

- **WHEN** an authorized caller sends `POST /v1/control/interrupt` with `pause_reminders: false`
- **THEN** the gateway executes the interruption without modifying the `paused` state of registered in-memory reminders

#### Scenario: Operator Resumes a Reminder Paused by Interrupt

- **WHEN** an explicit interrupt paused a repeating reminder and the operator later sends `PUT /v1/reminders/{reminder_id}` with `paused: false`
- **THEN** the reminder resumes normal scheduling according to its updated definition

## MODIFIED Requirements

### Requirement: Due effective reminders remain gateway-owned low-priority internal prompt delivery

When the effective reminder becomes due, the gateway SHALL treat delivery of that reminder as gateway-owned internal execution behavior rather than as a new externally visible public request kind.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Before a due effective reminder starts execution, the gateway SHALL require:

- request admission to be open
- no active terminal-mutating execution
- zero durable public queue depth
- no enabled mail-notifier channel currently running a poll or dispatch cycle, holding a pending deferred-mail wakeup, or due for an immediate poll cycle
- the effective reminder not to be paused

If those conditions are not satisfied when the effective reminder becomes due, the gateway SHALL keep that reminder pending in memory and SHALL retry later instead of dropping the reminder or converting it into durable queued work.

A paused effective reminder SHALL keep its ranking position and SHALL continue blocking lower-ranked reminders until it is resumed, reranked, or removed.

Repeating reminders SHALL maintain at most one pending due occurrence per reminder. Missed intervals during a busy or paused period SHALL NOT produce a catch-up burst of multiple immediate deliveries once the reminder becomes eligible again.

When a due effective reminder uses semantic `prompt` delivery, the gateway SHALL submit exactly that reminder prompt through the existing internal prompt-delivery path.

When a due effective reminder uses `send_keys` delivery, the gateway SHALL submit raw control input through the same exact control-input lane used by gateway send-keys behavior.

For send-keys reminders:

- the gateway SHALL interpret `<[key-name]>` tokens using the same raw control-input grammar used by the gateway send-keys path,
- the reminder SHALL NOT expose a reminder-specific `escape_special_keys` override,
- the gateway SHALL NOT submit `title` or `prompt` text as terminal input for that reminder,
- `ensure_enter=true` SHALL ensure that the delivered control-input sequence ends with exactly one trailing Enter,
- `ensure_enter=false` SHALL preserve the supplied sequence exactly.

#### Scenario: Busy gateway defers a due effective reminder

- **WHEN** the effective reminder becomes due while request admission is blocked, active execution is running, or durable public queue depth is non-zero
- **THEN** the gateway does not start that reminder immediately
- **AND THEN** the effective reminder remains pending in memory until a later safe execution opportunity

#### Scenario: Pending or due mail notifier preempts an overdue effective reminder at idle

- **WHEN** an active turn completes while both an overdue effective reminder and an enabled mail-notifier channel with pending deferred mail or a due poll exist
- **THEN** the gateway defers the reminder and allows the mail notifier to perform live verification and delivery first
- **AND THEN** the reminder runs only after the session becomes idle again with no pending or due mail-notifier work

#### Scenario: Paused effective reminder blocks lower-ranked due reminders

- **WHEN** the effective reminder is paused and one or more lower-ranked reminders are already due
- **THEN** the gateway does not submit the paused reminder delivery
- **AND THEN** it also does not submit the lower-ranked reminder deliveries while the paused effective reminder still owns the ranking slot

#### Scenario: Due reminder does not expand the public request-kind set

- **WHEN** an effective reminder is delivered after becoming due
- **THEN** the gateway executes the due reminder internally under its registered effect
- **AND THEN** the public request-kind set remains unchanged

#### Scenario: Send-keys reminder delivers raw control input without title or prompt text

- **WHEN** a due effective reminder uses `send_keys`
- **THEN** the gateway submits the reminder's control-input sequence through the raw control-input lane
- **AND THEN** it does not synthesize `title` or semantic `prompt` text into that terminal input

#### Scenario: Send-keys reminder with ensure-enter true ends with one trailing Enter

- **WHEN** a due effective reminder uses `send_keys` with `ensure_enter=true`
- **THEN** the gateway delivers a control-input sequence that ends with one trailing Enter
- **AND THEN** it does not deliver two trailing Enter presses when the caller already supplied `<[Enter]>`

#### Scenario: Send-keys reminder with ensure-enter false preserves exact sequence

- **WHEN** a due effective reminder uses `send_keys` with `ensure_enter=false`
- **THEN** the gateway delivers the supplied control-input sequence exactly
- **AND THEN** it does not append an implicit Enter
