# Proposal

## Why

`houmao-cccc-gateway` mixes deployment settings, its private signing key, Actor bindings and client grants in one editable JSON file. Operators need host access to change keys, and a binding edit can make every client unavailable until restart. The gateway needs a live admin API and durable records that survive changes to startup configuration.

## What Changes

- **BREAKING** Start the gateway with CLI options or YAML. Materialize the resolved settings in an output-only `service.json`. Move the service identity, admin roster, bindings, client public keys, grants, revocations and revisions into the private SQLite database alongside coordination records.
- Accept initial admin public keys through either startup path. A fresh service with a supplied key starts protected before the first request. Restarts preserve the retained roster and never restore removed keys.
- Allow any caller to use the admin API while the verified admin roster is empty. This includes enrolling clients. Open access records no administrator membership. The first online admin must prove possession of the proposed key.
- Require a current enrolled admin key on every admin route once the first key commits. Removing the last admin reopens administration. Neither transition changes client enrollment, grants, outstanding client proofs or active client sessions.
- **BREAKING** Replace local registry edits and service-generated client secrets with API-backed administration of admin keys, passive Actor bindings, client public keys and allowed actions. Clients keep their private keys. There is no self-enrollment route.
- Retain signed, binding-scoped chat, Mail, recovery and notification operations in every admin mode. Preserve the private IPC connection to stock CCCC.

## Capabilities

### New Capabilities

- `cccc-gateway-administration` defines startup inputs, the effective JSON snapshot, first-start enrollment, live admin authorization, management resources and administrative CLI behavior.

### Modified Capabilities

- `cccc-gateway-binding` replaces operator-only provisioning with client public-key enrollment through the authorized admin API and defines how live grant and binding changes affect clients.
- `cccc-external-receiver` separates Actor authentication from admin admission and requires one durable SQLite authority for gateway identity, access records and coordination.

## Impact

The change affects the optional `houmao-cccc` wheel, its two executables, deployment examples, reference docs, stock setup tools, qualification drivers and gateway tests. Operators must replace the old service configuration and provisioning workflow. Existing unversioned state must be recognized and protected against accidental reinitialization. The plan includes a documented cutover without automatic legacy import.

The existing agent gateway reserves scoped grant administration for its local owner. Here, the CCCC service explicitly delegates client management to its own admin API. Agent gateway policy, native CCCC, socket permissions, message formats and the managed and standalone client entry points stay independent.
