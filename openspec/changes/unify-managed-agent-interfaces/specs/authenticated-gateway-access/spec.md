# Spec Delta

## ADDED Requirements

### Requirement: Content Projection and Discovery Respect Current Caller Authority

The host SHALL authorize live capability discovery and filter it by the caller’s current visibility. It SHALL authorize both the selected list and content projection before exposing preview text or a body checksum. A full read, marker, progress lookup, and investigator trace SHALL each enforce their declared effect on the exact instance, event and recipient scope.

#### Scenario: A Former Header-Only Grant Opens the Addressed Inbox

- **WHEN** a caller has permission to list old header metadata but lacks content authority on that binding
- **THEN** the content-bearing inbox operation fails before reading, returning a cached preview, or revealing a digest
- **AND** the typed response identifies an authorized recovery path when policy permits disclosure

#### Scenario: A Recipient Uses a Progress Handle

- **WHEN** a verified recipient checks status for its copy of a broadcast
- **THEN** it can see only its original registration’s permitted facts, while the sender can inspect the original addressed registrations
- **AND** holding the handle does not authorize a different recipient mark, a restricted trace, or disclosure of a body through a status read

### Requirement: Reconciliation and Typed Queries Bind the Original Request

The harness SHALL sign and verify the exact operation, target, caller, instance, registration, path, query and body under existing request-proof rules. Read-only reconciliation SHALL check ownership of the original operation. A replaceable connection, foreign operation ID or public route SHALL provide no substitute authority.

#### Scenario: Someone Alters an Email Binding or Chat Operation Identifier

- **WHEN** the signed email GET query changes its `expected_binding_id`, or the signed chat write body changes its `operation_id`
- **THEN** ingress rejects the proof before disclosing a page or mutating state

#### Scenario: A Caller Checks Another Caller’s Operation

- **WHEN** another principal or a recreated Actor supplies an operation ID that was created under the original caller and registration
- **THEN** the gateway refuses it without disclosing whether that caller’s event exists or replaying an operation

#### Scenario: A Requester Attempts a Verbatim Prompt

- **WHEN** the caller has only `agent.request.submit` and sends verbatim control input or a legacy generic control envelope
- **THEN** admission enforces the direct control permission and its native effects, and the caller cannot gain those permissions by using a public notice or the passive proxy
