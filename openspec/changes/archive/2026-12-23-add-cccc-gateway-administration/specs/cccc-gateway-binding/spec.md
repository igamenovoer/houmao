# Spec Delta

## MODIFIED Requirements

### Requirement: Explicit Client Enrollment Binds One Principal to One Registration

Only the authorized CCCC gateway admin API SHALL enroll a client, binding its distinct public key to a principal, client type, allowed actions and one registration. The binding SHALL pin a Houmao owner, CCCC installation, Group ID and generation, and Actor ID and generation. The service SHALL authenticate each ordinary request, restrict it to that binding and deny ungranted actions. Client enrollment SHALL grant no admin membership.

#### Scenario: A Profile and a Managed Client Share an Owner

- **WHEN** an authorized admin API caller enrolls two clients for the same owner and registration with different action sets
- **THEN** each can perform only its own granted actions and both see the same registration's inbox
- **AND** neither credential permits inspecting the other's private operations or substituting a different owner

#### Scenario: A Client Credential Is Revoked

- **WHEN** an authorized admin API caller revokes an enrollment with outstanding proofs or a live subscription
- **THEN** the service rejects further operations under that enrollment, retires the subscription and fences its managed lease
- **AND** a separately enrolled client retains its own permitted access

#### Scenario: A Standalone Client Requests Managed Authority

- **WHEN** a profile uses its ordinary client credential to ask for notification control, automatic observation submission, operator recovery or enrollment changes
- **THEN** the service rejects that action even if the same owner also has a managed client or administration is open

#### Scenario: An Open Enrollment Continues After Administration Closes

- **WHEN** a caller enrolls managed and standalone clients while the roster is empty and another caller registers the first admin key
- **THEN** both clients continue with their existing keys, bindings, allowed actions, inboxes and receipts without reapproval
- **AND** an otherwise valid client challenge, stream and managed lease survive the admin change
- **AND** a restart preserves both enrollments and the keyed admin roster while the clients establish fresh connections

#### Scenario: A Registration Claim Is Invalid

- **WHEN** an enrollment uses an unknown or retired binding, a duplicate active client key, a reused enrollment ID or an action outside the selected client type
- **THEN** the gateway rejects it before granting any permission and leaves earlier enrollments unchanged

## ADDED Requirements

### Requirement: Client Changes Take Effect on the Running Gateway

An authorized admin API caller SHALL be able to replace the explicit action set, rotate a public key or revoke an enrollment. The gateway SHALL recheck current enrollment, binding and permission before a protected handoff or further stream disclosure. Each change SHALL invalidate superseded authority without changing the principal, client type, registration, other clients or recorded outcomes. A revoked enrollment SHALL remain revoked.

#### Scenario: A Permission Is Withdrawn While a Request Waits

- **WHEN** a managed client's send or stream permission is removed before the pending handoff or next disclosure
- **THEN** the old permission cannot authorize that effect and affected streams and leases retire
- **AND** new requests can still use retained actions and a completed handoff retains its original outcome

#### Scenario: A Key Is Rotated

- **WHEN** an authorized caller replaces an enrolled public key for the same client
- **THEN** the old key, outstanding proofs and subscriptions lose authority immediately
- **AND** the new key can reconcile the original caller's operations under its current permissions without restarting the gateway

#### Scenario: A Caller Tries to Repurpose a Client

- **WHEN** a caller tries to change the principal, client type or binding through a grant or key update, or to rotate a revoked credential
- **THEN** the gateway refuses the update and preserves the old enrollment history

### Requirement: Live Binding Management Respects Native Registration Identity

Binding creation SHALL verify an existing eligible passive Actor and pin its Group and Actor generations before admitting clients. The gateway SHALL record the initial observation boundary once per registration. Retirement SHALL disable dependent client authority and intake without modifying CCCC membership, erasing coordination records or interrupting other bindings.

#### Scenario: A New Actor Is Bound While Other Clients Are Active

- **WHEN** an authorized admin API caller binds an eligible Actor with existing history
- **THEN** clients can enroll and use it on the running service without receiving historical chat as new arrivals
- **AND** other registrations keep their intake leases and observation boundaries

#### Scenario: The Native Registration Cannot Be Verified

- **WHEN** the Actor is missing, unsafe, from a different generation or already bound to another owner
- **THEN** the gateway refuses the binding without publishing partial access, creating an Actor or launching a process

#### Scenario: A Binding Is Retired During Managed Intake

- **WHEN** an authorized caller retires the binding
- **THEN** dependent credentials, pending proofs, handles, streams and leases lose authority
- **AND** a later binding cannot inherit those credentials or transfer the old registration's evidence to another owner or generation
- **AND** restoring access for the same owner and registration preserves its unread and notice history and requires fresh client enrollment
