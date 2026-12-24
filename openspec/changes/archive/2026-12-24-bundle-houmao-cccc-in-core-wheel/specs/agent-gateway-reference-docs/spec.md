# Spec Delta

## MODIFIED Requirements

### Requirement: Gateway Plugin Guides Report Declared Compatibility

The CCCC integration and gateway plugin author references SHALL report SDK compatibility and packaging accurately. The CCCC reference SHALL instruct single-wheel `Houmao` installation (`uv tool install houmao`) and distinguish gateway SDK compatibility, CCCC client protocol, stock daemon IPC capabilities, upgrade cleanup of retired standalone `houmao-cccc` wheels, trust boundaries, enrollment, shared state, and native evidence limits.

#### Scenario: Operator Checks CCCC Installation Requirements

- **WHEN** an operator consults the CCCC reference or the third-party plugin author guide
- **THEN** the CCCC reference instructs single-wheel `Houmao` installation (`uv tool install houmao`) without a second `houmao-cccc` wheel and identifies the stock release tested and required daemon operations
- **AND THEN** the plugin author guide reflects the SDK and Houmao dependency declarations for independent third-party packages such as the example plugin

#### Scenario: An Operator Selects an Existing Local Daemon

- **WHEN** an operator follows the installation and readiness procedure
- **THEN** the reference shows how to run `houmao-cccc-gateway` alongside stock CCCC, select private Unix IPC, verify passive membership, enroll clients and check each connection independently
- **AND** no upstream patches, build, receiver grant or separate progress server is required

#### Scenario: An Administrator Separates Local OS Accounts

- **WHEN** the service and agents run on the same host or in one container under different users
- **THEN** the guide shows authenticated local client access and recommends reserving the daemon socket, CCCC home and service state for the trusted account
- **AND** it explains that Houmao neither sets nor guarantees these native access restrictions and direct socket users can supply a sender outside Houmao's checks

#### Scenario: Clients Run in Other Containers or on Other Hosts

- **WHEN** an operator deploys remote plugins and profiles
- **THEN** the guide shows a verified HTTPS endpoint for the CCCC gateway, independent client credentials, key rotation and revocation, and private local IPC behind the service
- **AND** it keeps native listeners and storage private, requires no shared volume or agent callback, and explains how to diagnose an incompatible or unavailable backend

#### Scenario: A Binding Is Recovered

- **WHEN** an operator investigates lost state or an interrupted Mail read
- **THEN** the guide distinguishes service state from agent gateway state, documents backup and restoration, and shows read-only reconciliation and separately authorized release of a blocked read

#### Scenario: An Operator Investigates Concurrent Native Activity

- **WHEN** an operator investigates a disabled recipient, an independent Mail read or lost local evidence
- **THEN** the reference explains native wake behavior, possible cursor changes, incomplete attribution and the recovery steps that preserve existing data
- **AND** it scopes identity enforcement to requests through the CCCC gateway and identifies previously patched qualification reports as historical
