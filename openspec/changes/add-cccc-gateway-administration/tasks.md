# Tasks

## 1. Startup Configuration and Durable Storage

- [ ] 1.1 Split deployment settings from credentials and enrollment models in `service_config.py`. Declare YAML support in the optional wheel and update the environment lock as needed. Test CLI-only, YAML-only and mixed inputs, list replacement, duplicate fields, invalid keys and legacy document rejection.
- [ ] 1.2 Version `coordination.sqlite3` in `service_store.py`. Store stable identity and signer, initialization metadata, admin memberships, bindings, enrollments, grants, revocations, revisions and audit entries. Extend recovery tests for private permissions, installation locks, missing markers, corrupt or incompatible databases and interrupted commits.
- [ ] 1.3 Initialize the complete empty or seeded roster before publishing the listener. Test both startup key sources, immediate denial of the first unsigned request on a seeded service, invalid seeds, rotation across restarts and the conflict between a supplied seed and retained empty roster.
- [ ] 1.4 Generate the owner-private effective `service.json` at startup. Verify it omits secrets and mutable records, editing or removing it never changes live behavior, and restart regenerates it while preserving service identity.
- [ ] 1.5 Update startup, backup and cutover guidance in `examples/cccc-gateway/README.md` and `tools/cccc/README.md`. Exercise the documented launches in isolated state and verify the legacy database remains untouched on rejection.

## 2. Administrator Admission and Roster

- [ ] 2.1 Add first-registration and keyed admin challenges independent of Actor enrollment in `service_auth.py` and the HTTP service. Test wrong keys, purposes, request targets, expiry, replay, listener changes and first enrollment with no Actors.
- [ ] 2.2 Implement the shared admin admission check, status and key list, addition and removal operations. Use a route matrix to verify unsigned open access, denial of bad proof, keyed protection of every read and write, nonmember denial and immediate reopening after last-key removal.
- [ ] 2.3 Commit authorization checks, expected revisions, roster transitions and sanitized audit entries atomically. Race two first keys, stale writers, a removed signing key and an open request across closing and reopening. Verify one winning commit and no stale effect or duplicate audit entry.
- [ ] 2.4 Document admin modes, request proof, the resource table and errors in `docs/reference/gateway/cccc.md`. Check the table against registered routes and verify public responses, errors and logs omit private material and membership lists.

## 3. Live Actor Bindings and Client Access

- [ ] 3.1 Load active bindings from SQLite and implement binding list, creation and retirement in the service and coordinator. Extend stock-provider tests for passive membership, generation changes, first boundary capture, same-owner reactivation, conflicting ownership and uninterrupted unrelated registrations.
- [ ] 3.2 Add client listing, public-key enrollment, grant replacement, rotation and revocation. Validate a shared action catalog in `service_protocol.py`. Test unknown actions, duplicate identities, invalid client types, forbidden reassignment, revoked keys and the managed, standalone and recovery operator limits.
- [ ] 3.3 Replace JSON reloads and startup enrollment caches in `server.py` with current SQLite checks for challenges, RPC and streams. Update `test_cccc_gateway_auth.py` to mutate through the API and verify unsigned Actor calls and cross-purpose proofs fail in both admin modes.
- [ ] 3.4 Order client handoff, stream disclosure and access changes per registration. Test revocation while waiting, lease and subscription retirement, uncertain notice preservation, unchanged receipts after rotation and unaffected peers sharing the same Actor.
- [ ] 3.5 Race open client enrollment against first-admin registration in both commit orders. Verify the winner's effects, no implicit admin membership, continued client proofs, grants, streams and leases after admin changes, and durable enrollments and revocations across restart.
- [ ] 3.6 Document live binding and client operations, the open enrollment consequence and recovery behavior in the package guide. Check the documented grants against the actual action catalog and verify no ordinary profile command can self-enroll.

## 4. Operator and Client Workflows

- [ ] 4.1 Add `houmao-cccc-gateway admin` commands for each resource and remove local registry writers. Exercise the commands with no service filesystem access, including open and keyed calls, first registration, revision conflicts, offline failure, endpoint pinning, redirects and verified HTTPS. Retain the separate `--recover` test.
- [ ] 4.2 Add client-local key generation, public-key export and descriptor import to `houmao-cccc`. Test private file handling, mismatched keys and bindings, pinned service identity, managed credentials and standalone profile use without a local agent gateway.
- [ ] 4.3 Replace combined JSON provisioning in `tools/cccc/stock_setup.py`, service fixtures and deployment helpers. Update `test_cccc_tooling.py` and run the revised setup examples to verify existing passive Actors can be bound and enrolled without transferring private keys.
- [ ] 4.4 Adapt `scripts/qualification/cccc/` and installed-wheel fixtures to the new startup and provisioning flow. Update their README and deployment examples. Verify the drivers select only valid grants and exercise the admin API without importing the retired file writers.

## 5. Integrated Verification

- [ ] 5.1 Run `pixi run lint`, `pixi run typecheck` and `pixi run pytest -q tests/unit/gateway_plugins`. Check that the optional package remains independently installable and the existing agent gateway authorization tests still pass.
- [ ] 5.2 Follow the installed-wheel and stock IPC procedures in `scripts/qualification/cccc/README.md` with isolated state. Run `pixi run pytest -q tests/integration/cccc` with the selected binary and wheelhouse. Verify separate OS accounts, remote HTTPS, protected startup, live enrollment, restart and chat and Mail reconciliation. Record actual results and any missing prerequisites.
- [ ] 5.3 Exercise the updated real-agent driver with the explicit Kimi Code DeepSeek Flash fixture and private external model configuration. Clear inherited tmux variables and use isolated servers. Verify managed receive, retrieval, reply and Mail with a shared stock gateway, recording only sanitized evidence and identifying any unexecuted checks.
