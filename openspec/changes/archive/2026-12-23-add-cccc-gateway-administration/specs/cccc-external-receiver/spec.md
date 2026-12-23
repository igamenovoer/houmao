# Spec Delta

## MODIFIED Requirements

### Requirement: Provider Credentials Authorize One Actor Registration

The CCCC gateway SHALL authenticate each managed, standalone or recovery operator request against a current client enrollment and binding in every admin mode. It SHALL derive the owner, Group, Actor, registration generations and allowed actions from the server record. A binding credential SHALL grant no gateway or CCCC administration, other Actor, human `user` identity or implicit management authority.

#### Scenario: Actor Token Is Used With Another Group

- **WHEN** a request attempts to select a Group or Actor outside the authenticated binding
- **THEN** the service refuses it before reading private history or changing state

#### Scenario: Actor Name Is Recreated

- **WHEN** the bound Group or Actor is removed and recreated with the same name
- **THEN** credentials, leases, handles and receipts for the old generation cannot target the replacement

#### Scenario: An Unauthorized or Replayed Request Arrives

- **WHEN** proof for an Actor operation is missing, expired, revoked, replayed or inconsistent with the target, action or request content
- **THEN** the service rejects the request before native I/O, including on loopback and when no credentials are enrolled
- **AND** valid proof without the required permission yields a distinct authorization failure

#### Scenario: Administration Is Open or an Admin Is Authenticated

- **WHEN** an unsigned caller on an open gateway or a caller with only admin proof requests chat, Mail, notification intake or operator recovery
- **THEN** the gateway refuses the Actor operation before native access
- **AND** the caller must use a separately enrolled client with the required type, binding and action

### Requirement: The CCCC Gateway Owns Coordination State

One CCCC gateway SHALL coordinate each installation. Its private SQLite database SHALL retain service identity and signing key, admin roster, bindings, client public keys, grants, revocations, revisions, enrollment boundaries, read decisions, operation identities, notice coverage and progress across restarts. Clients SHALL use authorized operations without sharing private storage. Durable records SHALL exclude message bodies and rendered prompts.

#### Scenario: Two Client Types Use the Same Registration

- **WHEN** separately authorized managed and standalone clients inspect the same registration from different machines
- **THEN** both see one consistent unread view and one native Mail cursor, with separate caller permissions, handles and private operation receipts

#### Scenario: Two Service Processes Claim the Same Installation

- **WHEN** another CCCC gateway starts against the configured installation while its coordinator is active
- **THEN** it cannot start a second authority over that installation or silently select a different state store

#### Scenario: The Service Cannot Restore Durable State

- **WHEN** required state is missing or inconsistent for an enrolled binding
- **THEN** dependent operations report recovery required without reconstructing prior acknowledgments from native history, reissuing pending mutations or notifying from a new empty state

#### Scenario: A Gateway Restarts After Access Changes

- **WHEN** a service restarts after a client key rotation, a grant change, a revocation and an admin key change
- **THEN** it uses the same service identity and signing key and the latest committed access and coordination records
- **AND** old challenges, network sessions and active leases cannot resume under the new process incarnation
- **AND** ordinary clients can reconcile recorded decisions with fresh proof and current permissions

#### Scenario: The Service Cannot Verify Its Authorization State

- **WHEN** required state for a known installation is missing, corrupt, incompatible or belongs to another installation
- **THEN** the service refuses startup or reports HTTP 503 on dependent live requests without disclosing protected data
- **AND** neither an old service snapshot nor an initial admin seed can substitute for the database or reopen administration

#### Scenario: A Process Exits During an Access Change

- **WHEN** the process exits before or after committing a client or admin update and before the caller receives a response
- **THEN** authorized inspection after restart shows either the complete earlier state or the complete committed change with its revision and audit entry
- **AND** recovery never silently reissues a native action or resets a registration boundary
