# cccc-gateway-administration Specification

## Purpose

Let operators configure a shared Houmao CCCC gateway at startup and manage its administrators, Actor bindings and client access while it runs.

## Requirements

### Requirement: Startup Produces an Effective Configuration Snapshot

The service SHALL accept deployment settings through CLI arguments alone or a YAML file, with explicit arguments overriding YAML and omitted settings using documented defaults. It SHALL write the effective settings and public service identity to a private `service.json` at startup. The snapshot SHALL exclude private keys and mutable access records. The service SHALL never consult the snapshot for configuration or authorization.

#### Scenario: The Operator Overrides a YAML Setting

- **WHEN** the operator supplies a YAML listener address and port with an explicit CLI port
- **THEN** the running listener and generated snapshot use the YAML address and CLI port
- **AND** an equivalent CLI-only launch produces equivalent settings

#### Scenario: Someone Edits the Snapshot

- **WHEN** someone edits or removes the generated JSON while the service runs
- **THEN** client access, administration and listener settings remain unchanged
- **AND** the next successful startup regenerates the snapshot from startup inputs and the retained service identity

#### Scenario: A Startup Document Attempts to Install Client Permissions

- **WHEN** startup receives the old combined service document, a private signing key, bindings or client enrollments as deployment settings
- **THEN** startup fails before accepting requests and reports how to provision the service without printing sensitive values

### Requirement: Startup Can Enroll Administrators Before Publication

The gateway SHALL accept one or more named admin public keys through repeatable `--admin-key` arguments or YAML `admin_keys`. On first initialization it SHALL commit the complete validated roster before accepting requests. An omitted seed SHALL create a verified empty roster. Subsequent starts SHALL preserve the retained roster and SHALL NOT replay the seed.

#### Scenario: A Seeded Gateway Starts Protected

- **WHEN** a fresh service starts with an initial public key through either supported input
- **THEN** the first unsigned admin request is refused and the holder of the registered key can administer the service immediately
- **AND** the service never exposes an open enrollment interval or needs an Actor binding for that admin

#### Scenario: Part of the Seed Is Invalid

- **WHEN** a supplied initial key is malformed or a public key is duplicated
- **THEN** startup refuses the whole seed before publication without creating a partially populated or open roster

#### Scenario: An Administrator Rotates the Initially Supplied Key

- **WHEN** a live admin enrolls a replacement, removes the original key and restarts with the original seed
- **THEN** the replacement retains its authority and the original key remains removed

#### Scenario: A Seed Would Unexpectedly Start an Existing Service Open

- **WHEN** the operator supplies a nonempty startup seed but the retained roster is empty
- **THEN** startup reports the conflict before publication and leaves the retained roster intact
- **AND** a deliberate restart without the seed honors the recorded open mode

### Requirement: Open Administration Confers No Membership

A verified empty service admin roster SHALL allow every reachable caller to use the admin API, including adding clients. The service SHALL record the actual caller or anonymous access. Using an open route or enrolling a client SHALL confer no admin membership. A nonempty roster SHALL protect every admin read and write with proof from a current admin key. The service SHALL reject invalid supplied proof in either mode.

#### Scenario: A Caller Registers a Client Before Any Admin Exists

- **WHEN** an unsigned caller registers a client public key for an eligible binding through the open admin API
- **THEN** the enrollment takes effect with its specified grants and the admin roster stays empty
- **AND** the caller can enroll its own client key through that same admin operation

#### Scenario: The First Key Protects the Entire API

- **WHEN** the first admin key commits after clients have been enrolled
- **THEN** unsigned admin status, list and mutation requests fail with HTTP 401
- **AND** ordinary client credentials, including recovery operator credentials, confer no administrative permission
- **AND** the registered admin can list and manage all earlier enrollments

#### Scenario: Bad Proof Accompanies an Open Call

- **WHEN** the caller provides an invalid, stale or wrong-purpose signature on an otherwise open admin operation
- **THEN** the gateway refuses the attempt without retrying it anonymously

### Requirement: Live Roster Changes Are Atomic

The gateway SHALL allow first online admin registration only with possession proof for the proposed key against the current empty roster revision. Subsequent additions and removals SHALL require the exact current admin key authorizing the request. Removing the final key SHALL reopen administration immediately. Changes in admin membership SHALL leave client records, grants, proofs, sessions and leases intact.

#### Scenario: Two Callers Try to Become the First Admin

- **WHEN** two valid first-key requests compete against the same empty roster revision
- **THEN** exactly one commits and the other receives HTTP 409 without adding a second key

#### Scenario: The First Caller Lacks the Proposed Private Key

- **WHEN** an open caller attempts to register the first admin without proving possession of the submitted public key
- **THEN** the gateway returns HTTP 401 and the roster remains empty

#### Scenario: An Open Client Enrollment Races the First Admin

- **WHEN** an open enrollment and the first admin registration compete
- **THEN** an enrollment committed first survives the transition unchanged
- **AND** an open enrollment still pending when the admin commits cannot subsequently commit under its earlier authority

#### Scenario: The Last Key Is Removed

- **WHEN** a current admin removes the final key
- **THEN** fresh unsigned requests can immediately administer the gateway and a new first admin can register
- **AND** no earlier signed admin request or request from a prior open period regains authority
- **AND** previously enrolled and previously revoked clients keep their respective states

### Requirement: Admin Proof Is Independent of Actor Credentials

The service SHALL support single-use, expiring challenges for first-key registration and keyed administration without requiring an enrolled client. Each proof SHALL bind its purpose, service, listener incarnation, selected key, relevant roster revision and exact HTTP request. A client or admin proof SHALL authorize only its own purpose. Admin interfaces SHALL follow the gateway's pinned endpoint and transport rules.

#### Scenario: An Administrator Connects Before Any Binding Exists

- **WHEN** the administrator verifies the selected service and signs a challenge for an admin request
- **THEN** the gateway can verify the request independently of any Group, Actor, client or managed agent gateway

#### Scenario: A Proof Is Reused or Retargeted

- **WHEN** the target, method, path, query, body, purpose or service incarnation changes, or a proof expires or is replayed
- **THEN** verification fails before disclosure or mutation

#### Scenario: A Remote Admin Selects an Unsafe Endpoint

- **WHEN** a remote endpoint uses plaintext HTTP, fails HTTPS verification, redirects or presents an unexpected service key
- **THEN** the client refuses the operation without forwarding proof or selecting an alternate endpoint

### Requirement: Administration Exposes Bounded Live Operations

Under `/v1/cccc/admin` the service SHALL expose status and revision, administrator key listing, addition and removal, binding listing, creation and retirement, and client listing, enrollment, permission replacement, key rotation and revocation. Each mutation SHALL recheck authority and the expected revision at commit and record its result and new revision atomically. The API SHALL exclude arbitrary SQL, daemon operations and startup settings changes.

#### Scenario: Two Administrators Edit the Same Policy

- **WHEN** two mutations use the same expected revision and one commits
- **THEN** the stale mutation returns HTTP 409 without overwriting the first result
- **AND** authorized inspection shows the new revision and committed state

#### Scenario: An Unauthorized Caller Inspects the Roster

- **WHEN** a caller lacks current authority on a keyed service
- **THEN** admin reads disclose no roster, clients, bindings or grants
- **AND** public identity and challenge responses disclose no admin records

#### Scenario: An Administrator Inspects the Service

- **WHEN** an authorized caller reads status or lists keys, bindings and clients
- **THEN** the response provides the requested identifiers, key fingerprints, current status, applicable grants and revisions
- **AND** responses, audit records and diagnostics omit private keys, private paths, reusable proofs and message bodies

### Requirement: Operators Can Administer the Running Gateway Remotely

The installed administrative CLI SHALL use the same HTTP operations and authorization as other admin callers. Client tooling SHALL support local key generation, public-key export and combining an enrollment descriptor with the matching local signer. No administrative operation SHALL require client private keys, shared storage or direct CCCC access.

#### Scenario: A Remote Operator Enrolls a Standalone Client

- **WHEN** an operator submits the client's public key, principal, type, binding and actions to the selected gateway
- **THEN** the operator obtains a public enrollment descriptor and the client can prepare an explicit profile using its local private key
- **AND** a mismatched signer or unexpected service or binding is rejected

#### Scenario: A Client Seeks Independent Enrollment on a Keyed Service

- **WHEN** a client offers only its own key or calls a messaging endpoint to obtain grants
- **THEN** the service creates no enrollment and offers no separate client self-enrollment path

#### Scenario: The Service Is Offline

- **WHEN** an operator asks the administrative CLI to change access while the selected endpoint is unreachable
- **THEN** the command reports unavailability without editing configuration or the database directly
