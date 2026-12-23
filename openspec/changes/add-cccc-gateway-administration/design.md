# Design

## Context

The shared service in `packages/houmao-cccc/src/houmao_cccc/` runs beside stock CCCC. Both the managed plugin and standalone profiles pin the service and an Actor registration. See [the proposal](proposal.md) for the operator problem.

- `server.py` reads the entire private configuration during challenges, proof verification and streams. Changes to the binding list produce a service-wide conflict. `service_operator.py` generates client secrets and rewrites the file.
- `service_store.py` already locks one installation and persists coordination in `coordination.sqlite3`. Its enrollment table stores identity digests alone. It cannot answer whether a signing key currently has a grant.
- `Coordinator.start()` creates per-registration locks and signals. `Messages.enroll()` captures an initial native ledger boundary. Live binding creation has to perform both jobs without resetting an existing inbox.
- Houmao's agent gateway checks first-key proof and the current roster inside a transaction in `src/houmao/gateway/access.py`. Its [owner policy](../../specs/agent-authorization-policy/spec.md) reserves scoped grants for the execution owner. The shared CCCC gateway has its own installation and explicitly permits remote administration of client grants.

## Goals / Non-Goals

**Goals**

Keep startup deterministic, give administrators one live path to mutate access, and make a first-admin transition safe for existing clients. An administrator can work from another host without an agent runtime, native daemon credentials or service filesystem access.

**Non-Goals**

Leave agent gateway policy, CCCC itself, native socket permissions, Group and Actor provisioning, automatic notification semantics and ordinary chat and Mail protocols unchanged. Exclude generic daemon forwarding, client self-service registration, remote database editing and a general role engine. A recovery `operator` remains a scoped client.

## Decisions

### 1. Resolve Deployment Settings Once

Keep the installed `houmao-cccc-gateway` executable. Use `--config PATH` for a strict YAML startup mapping. Also support a complete launch with individual flags. Resolve defaults, then YAML, then explicitly supplied CLI fields. Validate `cccc_home`, `state_dir`, `host`, `port`, `base_path` and `max_request_bytes` with the existing path and listener constraints. The default listener remains `127.0.0.1:8850`. Reject duplicate fields, unknown fields and the old combined configuration. Declare the YAML dependency in the optional wheel.

Accept repeatable `--admin-key NAME=PUBLIC_KEY` entries or YAML `admin_keys` entries with `principal` and `public_key`. Use quoted OpenSSH Ed25519 public key lines, normalized to the existing raw Ed25519 representation for verification. CLI entries replace the entire YAML list. Validate distinct key fingerprints and nonempty labels before initializing any state. The startup operator supplies public material only.

```mermaid
flowchart LR
    YAML[Startup YAML] --> Resolve[Validate effective settings]
    CLI[CLI flags] --> Resolve
    Resolve --> Start[Lock installation and open state]
    Start --> DB[(coordination.sqlite3)]
    DB --> Ready[Verify identity and roster]
    Ready --> Snapshot[Write service.json]
    Snapshot --> Serve[Accept requests]
    Serve --> API[Admin API]
    API --> DB
    Serve --> RPC[Client RPC and stream]
    RPC --> DB
    RPC --> IPC[Private CCCC IPC]
```

Write `<state_dir>/service.json` atomically with owner-only permissions before publishing the listener. Include resolved deployment settings, snapshot version, service ID and public signing key. Exclude seed material, the live roster, bindings, grants and secrets. Keep paths private to the local snapshot. Distribute just the public identity and intended endpoint to clients through the operator's trusted channel. Settings change on restart. Reading this JSON during requests would recreate the current second source of authority.

### 2. Initialize an Independent Roster in the Existing Database

Keep the installation lock, canonical CCCC home check, private directory and paired installation markers. Extend private-file checks to SQLite sidecars. Version the SQLite schema. Generate a stable service ID and server signing key once in the private database. Check their consistency against the installation on restart. Use separate records for these concerns.

| Records | Durable facts |
| --- | --- |
| Installation and authorization metadata | Identity, signing key, schema, initialized roster, access revision, roster revision and open epoch |
| Admin keys | Public key, fingerprint, principal label and membership revision |
| Bindings | Immutable owner, Group and Actor IDs and generations, registration scope, binding ID and retirement |
| Clients and grants | Enrollment ID, principal, type, public key, binding, exact actions, revision and revocation |
| Admin audit | Revision, operation, target, caller fingerprint or anonymous provenance, time and outcome |
| Existing coordination | Inbox boundary, ACKs, operation receipts, handles, audiences, progress, notice coverage and uncertain outcomes |

An initialized roster has an explicit record even when its key set is empty. Commit initial identity and the whole seed together. A supplied seed makes the first request subject to keyed policy. On an existing installation load the stored roster. Repeated seed arguments never overwrite a live rotation. If a nonempty seed would accompany a retained empty roster, refuse publication with guidance to start deliberately without it and use first-key enrollment in a trusted environment. This avoids silently starting open or resurrecting a removed key.

A missing database with an existing marker, unsupported schema, incomplete initialization or invalid identity requires recovery. Check for loss or replacement during service use as well. Do not derive open mode from an exception or an absent row. A separate policy database would complicate atomic binding activation, retirement and recovery. The process keeps fresh challenges, connections, locks, subscriptions and live leases in memory. Preserve lease epochs and uncertain outcomes in SQLite.

### 3. Separate Admin Admission From Client Authentication

Use the existing gateway's request-bound Ed25519 signing code. Its client challenge requires an enrolled binding, which cannot authorize the first key on an empty service. Add a bounded, service-signed `POST /v1/cccc/admin-challenge` endpoint outside the protected resource prefix. It grants no access and returns no lists or grants. Keep `/v1/cccc/identity` limited to public identity and protocol information.

| Operation | Verified empty roster | Nonempty roster |
| --- | --- | --- |
| Admin status, lists, bindings and client mutations | Any caller, including an unsigned caller | Current admin proof |
| Add admin | Proposed key signs the first registration | Current admin signs the addition |
| Remove admin | No entry to remove | Current admin signs, including for removal of its own key |
| Client RPC or stream | Current enrolled client proof and exact grant | Same requirement |

Give first registration and keyed administration distinct proof purposes, separate from client proofs. Bind a single-use nonce and expiry to the selected service, incarnation, purpose, key fingerprint, roster revision, HTTP method, full path, query and body digest. Include the candidate label and key in the signed first enrollment. Verify the pinned server signature and request before signing. Keep numeric loopback HTTP and verified remote HTTPS, preserve base paths and refuse redirects. Reject malformed or stale proof without an unsigned fallback.

Check first-key possession and the empty revision again when committing. A second valid contender receives HTTP 409. A new open period begins when the last admin leaves. Track the open epoch so a stale unsigned request cannot commit after an intervening keyed period. A verified admin in the agent gateway, a client name and a matching principal label supply no CCCC admin qualification. Borrowing agent policy directly would couple service availability to one agent's runtime and owner domain.

### 4. Use Resource Operations With Explicit Revisions

Mount the following resources under the configured base path and `/v1/cccc/admin`. All reads, including status, use the same admin admission rule. Bound list sizes and use opaque continuation values. Keep the response limited to the selected resource.

| Method | Path | Effect |
| --- | --- | --- |
| GET | `/status` | Return service ID, mode, access and roster revisions and counts |
| GET, POST | `/keys` | List admin fingerprints and labels or enroll a named public key |
| DELETE | `/keys/{key_id}` | Remove this admin membership |
| GET, POST | `/bindings` | List bindings or verify an existing Group and Actor and bind them to a Houmao owner |
| DELETE | `/bindings/{binding_id}` | Retire a binding and its dependent authority |
| GET, POST | `/clients` | List enrollments or register a public key, principal, type, binding and actions |
| PUT | `/clients/{id}/permissions` | Replace the exact action set |
| PUT | `/clients/{id}/key` | Replace the active public key and return the updated descriptor |
| DELETE | `/clients/{id}` | Revoke an enrollment and retain its identity history |

Every write includes `expected_revision` in the query, covered by the signature when proof is required. First registration obtains that value from open status. Use one short SQLite write transaction to recheck admission, compare the access revision, update the selected records, advance revisions and append a sanitized audit entry. Record the open caller as anonymous unless independently verified. Increment the access revision for admin mutations only. Client traffic never competes for that revision.

Use HTTP 401 for missing required or invalid proof, 403 for verified insufficient authority, 409 for revision or identity conflicts, 422 for invalid inputs and 503 for unavailable state. On a lost response inspect the revision and affected records before retrying. Require a fresh decision for a conflicting mutation. Whole-document replacement could silently overwrite another operator's grants.

### 5. Keep Live Client Effects Scoped to the Registration

Maintain separate roster, binding and enrollment revisions. Administrative writes compare the access revision. Ordinary proofs and streams check the exact enrollment and binding revisions independently of admin membership. A first or last admin transition never invokes client revocation or invalidates client challenges.

- **Binding creation.** Accept the owner, Group and Actor identifiers on the binding route only. Resolve generations using private read-only IPC, check any expected generations, verify passive membership and capture the native boundary. Under the registration lock, reuse an existing same-owner boundary or commit a new boundary with an immutable binding. Create the runtime lock and signal before admitting clients. Reject conflicting owners, unsafe Actors, duplicates and partial results. A fresh generation gets a distinct registration.
- **Client operations.** Validate each type and action against one catalog shared with RPC and stream checks, including `lease.stream` and `progress.inspect`. Preserve managed-only notices, standalone handles and operator-only `mail.recover`. A credential update cannot move an enrollment to a different principal, type or registration. Key rotation preserves the caller scope used for receipts.
- **Concurrency.** Use the same per-registration lock for final client handoff and access changes affecting that registration. Recheck the captured authorization after waiting and before handoff or disclosure. Keep native awaits outside SQLite transactions. Order native handoff and recording its decision against revocation. Allow handed-off work to settle under the original operation ID. Check streams again after awaiting an offer and before yielding it.
- **Retirement.** Invalidate affected challenges, stop superseded subscriptions, retire affected leases and preserve uncertain notice starts. Retirement disables dependent enrollments in the same commit. Keep historical identities and registration evidence. A new binding for the same verified owner and native registration needs fresh client enrollment. Other registrations remain live.

Rebuilding the entire coordinator after every admin change would drop unrelated subscriptions. Restore active binding resources on process start and activate or retire individual registrations at runtime.

### 6. Keep Signing Keys With Their Holders

Expose `houmao-cccc-gateway admin` as an HTTP client for the resource table. It selects an explicit endpoint, public service pin and, when required, an owner-private signer. Use an explicit first-registration operation for candidate proof. Keep `--recover` on the existing authenticated operator RPC. Remove local `--enroll`, `--rotate`, `--revoke` and service-side credential generation.

Add local key generation, public-key export and credential preparation to `houmao-cccc` without requiring an existing profile. The operator supplies the client public key to the admin API and returns a public descriptor with the service ID and pin, binding with generations, enrollment ID, key fingerprint, principal, type and grants. The client selects its endpoint, checks the descriptor against the intended service and local signer and builds the owner-private credential consumed by existing profiles and managed plugins. The service verifies actual key possession on requests. Generating private keys at a remote admin terminal would require another secret distribution channel.

## Risks / Trade-offs

- **Open access permits persistent changes** → Anyone who reaches an open service can enroll their own client or claim first administration. Document this at startup and in CLI help. Seed the first launch for protected deployments. Make preexisting grants visible for review after bootstrap.
- **A last-key removal immediately reopens access** → Show the resulting mode and document adding a replacement before retiring the old key. Preserve explicit removals across restart.
- **The database contains the service signing key** → Restrict directories, database, sidecars and backups to the service account. Exclude private material from remote reads, generated JSON, logs, validation output and qualification reports.
- **Native membership can change during binding** → Revalidate the pinned generations and passive posture on each sensitive use. Suspend the affected binding on mismatch. Operators remain responsible for native socket and Web isolation.

## Migration Plan

1. Stop the old service, resolve pending operations where possible and back up its private JSON, entire coordination directory, sibling installation marker and matching native state. Preserve this backup for rollback.
2. Reject legacy input and unversioned databases with explicit cutover guidance. There is no automatic import. For an intentional fresh deployment, select a new private state directory, supply deployment settings and initial admin keys, then verify keyed operation before exposing the endpoint.
3. Recreate bindings and enroll client public keys through the API. Redistribute the new service pin and public descriptors. Verify managed and standalone access, current generations, inbox boundary and Mail cursor before resuming traffic. A fresh deployment starts a new Houmao history boundary and cannot reconstruct earlier receipts, ACKs or uncertain outcomes from CCCC.
4. To roll back before resuming writes, stop the new process and restore the earlier release and its matched backup. If new native writes occurred, reconcile them before any rollback. Never run competing coordinators or combine snapshots from different service identities.
