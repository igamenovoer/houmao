# kimi-web-control Specification

## Purpose

Specify the managed native Kimi browser host, authenticated control, and exact session and prompt identity.

## Requirements

### Requirement: Kimi Web binds one native browser and control session

A `(kimi, web)` launch SHALL admit eligible Kimi Code builds at or above 2.6.0 and start `kimi web --no-open` in the selected private home and execution context. Before declaring readiness, the owner SHALL verify the expected host, listener, native API, session, and workspace. Public discovery SHALL expose a token-free browser handoff.

#### Scenario: Browser and gateway use the same conversation

- **WHEN** a person opens the verified native session and an authorized gateway addresses that session
- **THEN** both observe the same native conversation and retain independent client lifetimes

#### Scenario: The port belongs to another process

- **WHEN** the listener or host fails verification
- **THEN** the owner reports unavailable and withholds credentials and control input

#### Scenario: A newer Kimi Web build passes verification

- **WHEN** Kimi Code 2.7.2 or a later eligible build provides the required native API and verified session
- **THEN** the owner publishes readiness for the bound session

#### Scenario: A newer build lacks the expected Web API

- **WHEN** an eligible build fails native Web verification
- **THEN** launch identifies the failed startup check and withholds readiness

### Requirement: Ordinary Kimi Web input checks readiness before sending

The owner SHALL serialize managed prompts, mailbox wakes, and plugin input. It SHALL check native readiness and current dispatch permission immediately before sending one native POST. The gateway SHALL preserve the native receipt when a browser changes readiness after the check.

#### Scenario: Active or queued work is visible at the final check

- **WHEN** the final readiness check observes busy, pending, or unavailable native state
- **THEN** the ordinary caller receives a refusal before the owner sends input

#### Scenario: A browser wins after the final check

- **WHEN** browser activity begins after the check and the native POST returns a queued receipt
- **THEN** the owner reports the exact managed request as queued and tracks its native prompt without submitting it again

### Requirement: Observation and interruption address exact native work

Kimi Web inspection SHALL retain native origin, session, prompt identity, and actual queue or terminal state. It SHALL preserve each provider-issued prompt ID exactly as recorded, including IDs issued for native task notifications. Passive reads SHALL avoid cold activation. Interruption SHALL target the exact verified prompt and SHALL remain available whenever the owned Kimi Web Host is connected and verified, even when ordinary prompt admission is `blocked_reconciliation`. Managed attribution SHALL require an exact match to the bound request.

#### Scenario: The browser starts a turn

- **WHEN** the owner observes a native prompt outside its managed correlation
- **THEN** the observation remains external or of unknown origin and cannot settle an unrelated managed request

#### Scenario: The submission response is lost

- **WHEN** Kimi may have accepted the original POST
- **THEN** the owner reconciles that prompt identity or reports uncertainty without replay

#### Scenario: Operator interrupts an active Kimi Web prompt during blocked reconciliation

- **WHEN** ordinary prompt admission is `blocked_reconciliation` while the owned Kimi Web Host remains connected with an active verified prompt
- **THEN** an authorized interruption aborts that exact captured native prompt instead of rejecting the interrupt for blocked prompt admission

#### Scenario: A native notification follows a managed turn

- **GIVEN** a verified session in which a managed turn has ended
- **WHEN** Kimi records a task notification with its own prompt ID, such as `task:bash-example:completed`, and runs another turn for it
- **THEN** passive state and incremental history remain available throughout the active and completed notification turn while native evidence remains current
- **AND** the start and settlement records expose the same native prompt ID and preserve the journal order
- **AND** the notification cannot complete, supply output for, or trigger replay of the earlier managed request

#### Scenario: Queued input becomes eligible after native activity finishes

- **GIVEN** an authorized plugin has an ordinary input queued for the verified session during a native task notification
- **WHEN** Kimi finishes the turn and the owner verifies idle state, an empty native prompt queue, and current dispatch permission
- **THEN** the existing binding can hand off the pending input once to the same session, with the notification still present in history
- **AND** while Kimi reports active work or a pending interaction the input stays subject to ordinary admission

#### Scenario: An operator interrupts a prompt with a provider-issued ID

- **WHEN** the operator requests interruption of a captured, still-active native turn whose prompt ID contains reserved URL characters
- **THEN** Kimi receives the exact original target ID within the verified session and the owner reports the native outcome
- **AND** a stale turn, changed binding, or mismatched managed operation causes a refusal before the owner sends an abort

### Requirement: Lifecycle preserves private access and exact continuity

Gateway reattachment SHALL use the verified native host and session. Stop and relaunch SHALL obey the saved owner authority. Native tokens and access-bearing URL fragments SHALL stay outside public handoff, shared records, and logs.

#### Scenario: Gateway is replaced during browser use

- **WHEN** the gateway reconnects to the same live host and session
- **THEN** the browser remains connected and the gateway can inspect exact managed work

#### Scenario: Relaunch selects the saved session

- **WHEN** an operator requests exact continuation after stopping the host
- **THEN** the owner verifies the new host and saved session and refuses stale prompt handles

### Requirement: An owned Kimi Web host supports gateway browser sign-in

The Kimi Web backend SHALL supply the owning gateway with a verified native browser destination using Kimi's token fragment. The destination SHALL use a qualified session path when the installed build supports it and use the verified native root when the browser must select the session in its UI.

#### Scenario: A fresh browser enters through the gateway

- **WHEN** an operator redeems a valid ticket for a supported live Kimi Web agent
- **THEN** the native UI uses its fragment authentication to open an authenticated browser session
- **AND THEN** the browser reaches the bound conversation through the qualified link or explicit native selection
- **AND THEN** Houmao's API binding remains independent of browser authentication

#### Scenario: Kimi host identity has changed

- **WHEN** listener, host, or conversation verification fails before the browser handoff
- **THEN** the backend withholds the private browser destination

#### Scenario: A fresh browser enters from an open gateway

- **WHEN** a clean browser opens the bare entry URL for a verified live Kimi Web agent with a valid empty roster
- **THEN** the gateway immediately redirects to Kimi's verified native browser destination
- **AND THEN** the native UI authenticates the browser and reaches the bound conversation by qualified link or native selection

### Requirement: Kimi Web Supports Configurable Turn Timeouts With Cancel-First Expiration

Kimi Web prompt execution SHALL remain unbounded by default (`turn_timeout_seconds = null`) while the owned host stays live, and SHALL accept explicit positive finite `turn_timeout_seconds` overrides. When an explicit budget expires on a live host, Houmao SHALL abort that exact captured prompt before degrading to `uncertain`. Unsupported `inactivity_timeout_seconds` overrides SHALL fail validation explicitly before dispatch.

#### Scenario: Explicit Turn Timeout Aborts the Exact Kimi Web Prompt

- **WHEN** a caller submits a Kimi Web prompt with an explicit finite `turn_timeout_seconds` and that budget expires while the native prompt is still active on a live host
- **THEN** Houmao aborts that exact captured native prompt and waits up to the bounded cancel-settlement window
- **AND THEN** when journal closure confirms interruption, Houmao settles the attempt as `interrupted` and leaves gateway admission `open`

#### Scenario: Inactivity Timeout Override Is Rejected Explicitly for Kimi Web

- **WHEN** a caller supplies `inactivity_timeout_seconds` for a Kimi Web prompt
- **THEN** validation rejects the request explicitly before reserving or dispatching native input

### Requirement: Kimi Web Supervision Uses the Selected Kimi Home

Kimi Web launch, stopped startup, and restart SHALL use the selected private `KIMI_CODE_HOME` for native process preparation. They SHALL work without `DSH_HOME` and SHALL leave unrelated provider homes untouched. Owner identity, listener authentication, and workspace verification SHALL remain mandatory before readiness.

#### Scenario: An Unmodified Kimi Web Fixture Starts and Restarts

- **GIVEN** an eligible Kimi Code executable, a valid Kimi Web configuration, and no `DSH_HOME`
- **WHEN** the operator launches the agent, restarts it, then stops and starts it
- **THEN** every successful activation verifies the owned host, authenticated listener, and selected workspace in the same Kimi home
- **AND** no DSH configuration or placeholder directory is required

#### Scenario: Another Provider Home Is Present

- **GIVEN** an unrelated DSH directory is visible to the execution owner
- **WHEN** the supervisor prepares a Kimi Web process, including when an explicit native child identity is configured
- **THEN** the DSH directory and its contents retain their ownership, permissions, and data

#### Scenario: Required Kimi Home Is Unavailable

- **WHEN** a Kimi Web invocation lacks the required Kimi home or cannot prepare it safely
- **THEN** startup fails promptly with a diagnostic identifying the Kimi home problem
- **AND** no fallback to a different home, unverified listener, or credential-bearing diagnostic is permitted
