# Spec Delta

## ADDED Requirements

### Requirement: DSH Web Turns Are Unbounded by Default With Configurable Budgets and Cancel-First Expiration

DSH Web prompt execution SHALL default to unbounded turn duration (`turn_timeout_seconds = null`, `inactivity_timeout_seconds = null`) while the owned Web Host process and authenticated control channel remain live. Control-plane startup, per-RPC, pre-handoff dispatch, and cancel-settlement bounds SHALL remain finite. When an explicit turn or inactivity budget expires on a live host, Houmao SHALL issue native cancellation first and settle as `interrupted` before ever degrading to `uncertain`.

#### Scenario: Long DSH Web Turn Survives Past 300 Seconds

- **WHEN** a managed DSH Web turn runs past 300 seconds without explicit `turn_timeout_seconds` or `inactivity_timeout_seconds` while the owned Web Host remains live
- **THEN** Houmao continues observing the turn without detaching, reporting uncertainty, or latching `blocked_reconciliation`
- **AND THEN** the turn settles cleanly as `completed` with verified native claims and usage accounting when the native turn ends

#### Scenario: Explicit Turn Timeout Cancels Cleanly Before Uncertainty

- **WHEN** a caller submits a DSH Web prompt with an explicit finite `turn_timeout_seconds` and that budget expires while the native turn is still running on a healthy host
- **THEN** Houmao issues native cancellation for that exact captured turn and waits up to the bounded cancel-settlement window
- **AND THEN** when native cancellation settles, Houmao records outcome `interrupted` with a structured timeout diagnostic and leaves gateway admission `open`

#### Scenario: Inactivity Timeout Pauses During Active Tools and Pending Interactions

- **WHEN** a caller submits a DSH Web prompt with `inactivity_timeout_seconds` and the agent executes a long tool call or waits on a native interaction
- **THEN** inactivity accounting pauses while any tool call or pending interaction is active and resets once that tool call or interaction completes
- **AND THEN** if the model stream stalls silently with no active tools or pending interactions beyond `inactivity_timeout_seconds`, Houmao initiates cancel-first interruption

#### Scenario: Unsettled Cancellation or Dead Host Degrades to Uncertain

- **WHEN** an explicit DSH Web timeout triggers native cancellation and cancellation fails to settle within the bounded cancel window or the owned Web Host exits
- **THEN** Houmao records the operation as `uncertain` without replaying the prompt

### Requirement: DSH Web Exposes Bounded Mid-Turn Activity Without Disk Churn

While a DSH Web turn is active, the managed Web Host companion SHALL maintain bounded in-memory activity metadata (`phase`, `last_activity_at_utc`, `activity_sequence`, `active_tool_count`, `thought_chunks_seen`, `message_chunks_seen`) derived from native streaming and session events, without writing token chunks to the evidence journal or history log. Receipt observation SHALL throttle receipt polling and write `web-receipt.json` only when material receipt state changes.

#### Scenario: Active Reasoning and Tool Execution Update Live Activity

- **WHEN** a bound DSH Web agent streams reasoning deltas, transitions to assistant output, or runs native tools during an active turn
- **THEN** Web state and receipt observations report advancing `activity_sequence`, current `phase` (`thinking`, `responding`, `tool_running`, `awaiting_permission`, or `cancelling`), `active_tool_count`, and fresh `last_activity_at_utc`
- **AND THEN** no raw reasoning text, tool arguments, or per-token records are written into `native-evidence.jsonl` or `web-receipt.json`

#### Scenario: Stable Receipt Does Not Thrash Disk

- **WHEN** an active DSH Web turn runs for multiple minutes without changing receipt status, turn claims, or terminal result
- **THEN** the observer polls on a bounded non-tight cadence and avoids rewriting identical `web-receipt.json` contents on every poll iteration

### Requirement: DSH Web Preserves Non-Root Ancestor Traversal and Distinguishes Permission-Fence Errors

When a root controller runs a DSH Web Host under an explicit non-root native identity (`NATIVE_PROCESS_UID` and `NATIVE_PROCESS_GID`), ancestor directories above the native home and `native-dispatch` fence SHALL preserve traverse-only access (`0o011`). If the native host cannot read a dispatch permission fence due to filesystem permission errors, it SHALL surface a secret-free permission diagnostic distinct from deadline expiration.

#### Scenario: Unreadable Dispatch Fence Reports a Distinct Secret-Free Diagnostic

- **WHEN** the managed DSH Web Host encounters a filesystem permission error while reading a dispatch permission fence file
- **THEN** the host refuses admission with a safe diagnostic distinguishing an unreadable permission fence from an expired dispatch deadline
- **AND THEN** the refusal omits filesystem paths, launch tokens, and credentials

### Requirement: Uncertain DSH Web Attempts Reconcile From Verifiable Native Receipts

When an active or `uncertain` DSH Web attempt lacks a persisted `web-result.json`, owner-admission reconciliation SHALL inspect the verified live host or persisted native receipt store for that exact operation and execution identity. If a verifiable terminal receipt exists, Houmao SHALL materialize `web-result.json`, reconcile managed usage accounting, and reopen ordinary admission without replaying the prompt.

#### Scenario: Uncertain Attempt Settles Automatically Once Native Receipt Is Terminal

- **WHEN** an observer disconnects or a gateway restarts mid-turn, leaving a DSH Web prompt attempt in `uncertain` state, and the bound native turn later finishes with a verifiable terminal receipt for the exact operation and execution identity
- **THEN** owner-admission reconciliation materializes the verified terminal result, settles managed usage accounting, and reopens ordinary admission
- **AND THEN** the prompt is never replayed

## MODIFIED Requirements

### Requirement: Web Interruption Targets the Intended Live Activity

An operator interruption SHALL target the observed active native turn in the expected incarnation and SHALL remain available on a connected verified host even during `blocked_reconciliation`. Request-scoped cancellation SHALL affect only activity or pending input proven to belong to that attempt, leaving newer unrelated activity untouched and retained native inbox work visible in shared state.

#### Scenario: Operator Interrupts Human-Started Work
- **WHEN** an authorized operator explicitly interrupts the currently observed human-started native turn
- **THEN** the same shared session records the interruption and the browser observes it

#### Scenario: Late Request Cancellation Finds Another Turn
- **WHEN** a programmatic attempt has ended and its late cancellation reaches a newer human-started turn
- **THEN** the cancellation refuses the mismatched activity and does not interrupt that human turn

#### Scenario: Operator Interrupts Active Turn While Admission Is Blocked for Reconciliation
- **WHEN** ordinary prompt admission is `blocked_reconciliation` due to an uncertain attempt while the bound DSH Web Host remains connected with a verified live turn
- **THEN** an authorized operator interruption targets and cancels that captured live native turn instead of failing with an unavailability error
- **AND THEN** ordinary prompt admission remains blocked until attributable settlement or explicit lifecycle recovery completes
