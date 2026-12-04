# Spec Delta

## ADDED Requirements

### Requirement: Kimi Web Supports Configurable Turn Timeouts With Cancel-First Expiration

Kimi Web prompt execution SHALL remain unbounded by default (`turn_timeout_seconds = null`) while the owned host stays live, and SHALL accept explicit positive finite `turn_timeout_seconds` overrides. When an explicit budget expires on a live host, Houmao SHALL abort that exact captured prompt before degrading to `uncertain`. Unsupported `inactivity_timeout_seconds` overrides SHALL fail validation explicitly before dispatch.

#### Scenario: Explicit Turn Timeout Aborts the Exact Kimi Web Prompt

- **WHEN** a caller submits a Kimi Web prompt with an explicit finite `turn_timeout_seconds` and that budget expires while the native prompt is still active on a live host
- **THEN** Houmao aborts that exact captured native prompt and waits up to the bounded cancel-settlement window
- **AND THEN** when journal closure confirms interruption, Houmao settles the attempt as `interrupted` and leaves gateway admission `open`

#### Scenario: Inactivity Timeout Override Is Rejected Explicitly for Kimi Web

- **WHEN** a caller supplies `inactivity_timeout_seconds` for a Kimi Web prompt
- **THEN** validation rejects the request explicitly before reserving or dispatching native input

## MODIFIED Requirements

### Requirement: Observation and interruption address exact native work

Kimi Web inspection SHALL retain native origin, session, prompt identity, and actual queue or terminal state. Passive reads SHALL avoid cold activation. Interruption SHALL target the exact verified prompt and SHALL remain available whenever the owned Kimi Web Host is connected and verified, even when ordinary prompt admission is `blocked_reconciliation`.

#### Scenario: The browser starts a turn

- **WHEN** the owner observes a native prompt outside its managed correlation
- **THEN** the observation remains external or of unknown origin and cannot settle an unrelated managed request

#### Scenario: The submission response is lost

- **WHEN** Kimi may have accepted the original POST
- **THEN** the owner reconciles that prompt identity or reports uncertainty without replay

#### Scenario: Operator interrupts an active Kimi Web prompt during blocked reconciliation

- **WHEN** ordinary prompt admission is `blocked_reconciliation` while the owned Kimi Web Host remains connected with an active verified prompt
- **THEN** an authorized interruption aborts that exact captured native prompt instead of rejecting the interrupt for blocked prompt admission
