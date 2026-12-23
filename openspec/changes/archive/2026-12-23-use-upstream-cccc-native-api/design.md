# Design

## Context

See [Why](proposal.md#why). The existing [client](../../../packages/houmao-cccc/src/houmao_cccc/client.py) assumes receiver HTTP v2. The [connection worker](../../../packages/houmao-cccc/src/houmao_cccc/plugin.py) requires `chat_inbox_notices_v1` before acquiring a lease. Even the [progress adapter](https://github.com/igamenovoer/houmao/blob/1ed5f363626370df78748f114c8dbbc3fd1287da/packages/houmao-cccc/src/houmao_cccc/progress_adapter.py) depends on `_external_receiver_intents`, an encoded sender generation and `event_append`. Upstream [removed raw appends in 0.4.69](https://github.com/ChesterRa/cccc/blob/v0.4.69/docs/release/v0.4.69_release_notes.md).

The source review covers upstream [v0.4.85 at e18ce4ec](https://github.com/ChesterRa/cccc/commit/e18ce4ec257686f8cc64dd433abcceb3d5b05c81). The [package](../../../packages/houmao-cccc/pyproject.toml) already supplies two client paths. Today both depend on patched receiver grants. The stock design still needs live qualification.

## Goals / Non-Goals

Keep the CCCC daemon independent of Houmao. Allow independent clients and managed plugins to use the same service across OS users, containers and hosts. Preserve native Actor attribution, caller accountability and shared read decisions. Limit prompt admission to the agent's own gateway.

The first release requires private Unix IPC on the service side. Native account administration, remote daemon access, a generic reverse proxy, automated host hardening, clustered service replicas and import of patched receipts are outside scope. A standalone profile confers no managed runtime authority.

## Decisions

### 1. Separate the Two Gateways

```mermaid
flowchart LR
    subgraph clients["Local agent account or remote host"]
        A["Managed agent or CLI"] --> P["Agent gateway with CCCC plugin"]
        S["Standalone houmao-cccc with profile"]
    end
    subgraph trust["CCCC trusted domain"]
        G["houmao-cccc-gateway"]
        G -->|Private Unix IPC v1| D["Stock CCCC daemon"]
        G <--> H[("Private Houmao metadata")]
        D --> L[("Native messages and Mail")]
    end
    P -->|Authenticated requests and subscription| G
    S -->|Authenticated requests| G
```

The **agent gateway** belongs to one managed agent. It owns host policy, verified caller context, agent readiness, count notices and local traces. The **CCCC gateway** is a dedicated service per CCCC installation. It authenticates clients, selects the permitted registration, translates allowed operations, stores coordination state and accesses the daemon. Package both clients and the service in the existing optional wheel. Keep the core package independent of CCCC.

| Placement of the client | Client to CCCC gateway | CCCC gateway to CCCC |
| --- | --- | --- |
| Same machine or container, separate OS accounts | Signed requests over explicitly configured numeric loopback HTTP or verified HTTPS | Private Unix socket under the trusted service account |
| Another host or container | Signed requests over HTTPS with certificate and hostname verification | Same private Unix socket on the CCCC side |

The administrator runs the service close enough to open the native socket. They restrict the socket directory, CCCC home, Web/admin listeners and network routes. Houmao documents the recommended restrictions. It does not change permissions, audit whether every agent can reach the socket, or block startup solely because another OS user could connect. [Native IPC accepts caller-provided attribution](https://github.com/ChesterRa/cccc/blob/v0.4.85/docs/standards/CCCS_V1.md#54-permission-and-visibility). Treat native events as CCCC evidence only. Direct native clients operate outside Houmao's identity checks.

Use the [daemon IPC v1 contract](https://github.com/ChesterRa/cccc/blob/v0.4.85/docs/standards/CCCC_DAEMON_IPC_V1.md) on a single operator-selected installation. Validate the local descriptor, Unix transport and response framing. Bound requests, streams, deadlines and cancellation. No client mounts the socket, opens a CCCC home or needs a native CLI. Reject arbitrary upstream methods and paths. Per-agent IPC would grant too much authority and require shared host access.

The private connection is independent of client distance. [Ordinary Web messages](https://github.com/ChesterRa/cccc/blob/v0.4.85/crates/cccc-web/src/routes/messaging/web_authority.rs) use the human identity. [HTTP MCP](https://github.com/ChesterRa/cccc/blob/v0.4.85/crates/cccc-web/src/auth.rs#L279-L297) needs administrative access and [peer messages require extra input](https://github.com/ChesterRa/cccc/blob/v0.4.85/crates/cccc-daemon/src/ops/messaging_recipients.rs#L392-L416). If IPC is unavailable, expose the affected features as unavailable. A future backend must independently qualify identity, exact content and receipt behavior. Never switch automatically to Web, TCP, a shell or another daemon.

### 2. Enroll Clients and Derive the Sender at the Service

Provision an existing Group and one distinct passive Actor per owner. Keep a service-private operator configuration outside the checkout and CCCC home. Separate the stable registration binding from the credentials that can act on it.

| Record | Fields and authority |
| --- | --- |
| Service | Stable service identity, listener, canonical installation, local daemon selection and private state location |
| Binding | Opaque binding ID, logical owner, installation, Group ID and generation, Actor ID and generation, enrollment boundary |
| Client enrollment | Stable principal, client type, binding ID, allowed actions, active public keys and revocation state |
| Client selection | Expected service identity, exact base URL including prefix, expected binding and owner, credential reference and optional deployment CA |

Allow multiple enrolled clients for one owner and registration. Give the managed plugin and each standalone client separate keys and action grants. A client-provided identifier can assert the expected binding but cannot establish authority. Prevent another owner from enrolling the same registration through ordinary calls. Keep enrollment, revocation and unresolved Mail recovery under separate operator authority.

Use a versioned Houmao interface for binding and capability checks, chat, Mail, receipts and managed notice operations. Reuse the [gateway's proof patterns](../../../docs/reference/gateway/operations/access.md) through supported public interfaces and established signing libraries. Bind a short-lived single-use challenge to the service identity and incarnation, enrollment, binding, action, method, target including query and body digest. Use a distinct signing purpose. Require server identity verification before submitting private content, reject redirects and keep private keys in the client account. Keep signed evidence, agent gateway ingress proofs and service authentication separate.

Check the enrollment and action for every request. Reject missing or invalid proof even on loopback or with an empty registry. Distinguish invalid authentication, denied actions, stale bindings and unavailable dependencies. Invalidate challenges and live subscriptions on revocation. A verified key rotation for the same enrollment preserves receipt scope. Refuse changes to its owner or registration. Recheck before dispatch. Bound live streams and reauthorize them on renewal.

For managed commands, the agent gateway enforces host action and instance policy before the plugin acts. [Open host policy](../../../docs/reference/gateway/operations/access.md) can admit anonymous callers. Require a verified caller for CCCC data and control operations even then. Keep the admitted caller separate from the service client and native Actor. Bind the caller scope into the signed service request and private trace. Only a managed worker can report observed queue or presentation facts. Only an addressed, verified managed-self request can report processing. A profile proves its own enrollment. Neither client receives the other's credential.

### 3. Keep Managed and Standalone Clients Explicit

Preserve `houmao-mgr agents self chat`, `houmao-mgr agents self cccc-mail` and instance routes. The manager uses the selected agent gateway. Its plugin opens only outbound requests and authenticated notice subscriptions to the CCCC gateway. The plugin requires no native socket, receiver grant or progress endpoint. Managed discovery and relaunch checks never acquire intake or read messages.

Keep `houmao-cccc` as a short-lived standalone client. Resolve `--profile NAME` from a named, owner-private profile in the operator-selected client configuration. Reject traversal, unsafe files, ambient selection and mismatched credentials. Use the same protected service operations as the plugin. Profiles work without an owner process, managed-self context, `--agent-id` or running agent gateway.

```bash
houmao-cccc --profile researcher chat send --to reviewer --text "Ready for review"
houmao-cccc --profile researcher chat inbox
houmao-cccc --profile researcher chat get-body "$HANDLE"
houmao-cccc --profile researcher chat reply "$HANDLE" --text "I will check it."
houmao-cccc --profile researcher chat mark-read "$HANDLE"
houmao-cccc --profile researcher mail peek
```

Use distinct handle scopes. The plugin keeps its existing instance and agent gateway generation checks. Standalone handles resolve across CLI processes through the same authenticated service enrollment. Bind each to a service, enrollment, registration, event and expiry. Recheck permissions on every use. Reacquire stale handles from authorized history. Sharing the inbox gives no access to another client's handles or private operation receipts.

Retire provider-direct `--direct-profile` and lease-based `chat pull`. Explicit `chat inbox` and per-message `mark-read` avoid competing with managed intake. A bare launch still grants no managed chat. An independent profile is a separate, deliberate choice. A failed managed command never invokes that path.

### 4. Verify Native Compatibility and Passive Membership

At startup and reconnect check `ping`, IPC version, advertised optional facilities and actual read-operation compatibility. Require the operations for the selected mode. Distinguish a missing stream from a broken daemon. Report push unavailable if unsupported and let an authorized operator select pull. Use the qualified release as a reproducible test baseline. Gate on capabilities and observed response shapes, avoiding exact-version lockstep and mutating probes.

At enrollment, connection, [relaunch](../../../src/houmao/agents/realm_controller/gateway_relaunch.py) and before sensitive operations, the CCCC gateway verifies `group_show` and `actor_list` against the binding. Return only safe membership fields. Independently qualify the client protocol, selected service identity, supported modes and limits. Expose only the intersection of client support, effective permissions and qualified backend operations. A missing or incompatible operation cannot authorize a fallback.

Qualify a disabled, unlinked `custom` Actor with no command, native session, linked profile or running owner. The operator uses an existing upstream runtime configuration. CCCC retains [disabled recipients in history](https://github.com/ChesterRa/cccc/blob/v0.4.85/docs/standards/CCCS_V1.md#51-recipient-tokens). A human [can re-enable a target](https://github.com/ChesterRa/cccc/blob/v0.4.85/crates/cccc-daemon/src/ops/messaging/message_wake.rs). The [custom default command](https://github.com/ChesterRa/cccc/blob/v0.4.85/crates/cccc-runtime/src/command.rs) is empty and the [PTY session](https://github.com/ChesterRa/cccc/blob/v0.4.85/crates/cccc-runtime/src/session.rs) rejects empty commands. Verify creation, peer messaging, human targeting and Group lifecycle with the real binary first. A failed native wake may appear in the UI. Preserve it as native evidence.

On unsafe launch configuration, running or unobservable ownership, re-enablement, replacement or removal, suspend the affected binding and require operator correction. Group pause or stop suspends automatic intake. A passive Group can have no running CCCC process for its members. Use Group state separately from process counts. Never start a connector, impersonate a supported native session or change the Houmao body. If passive participation cannot be qualified, block cutover with the failing case.

### 5. Keep Coordination Private to the CCCC Gateway

Use one active process per installation, with an exclusive lock and one private SQLite database under the service account's canonical state root. The lock covers service startup through shutdown. Reject a second coordinator, unusable locking or unexpected state identity. The operator configures a single service for the installation. A shared file across agent accounts would expose other owners' data and would not coordinate remote clients.

Key registration state by installation, Group generation and Actor registration. Persist the initial enrollment boundary independently of individual client enrollments. Store native positions, unread entries, acknowledgments, notice epochs and coverage, original audience records, operation digests and scoped evidence. Losing a client profile or rotating its key cannot reset this state. Missing or mismatched service state after enrollment requires explicit recovery. Native history cannot reconstruct previous Houmao decisions.

Keep transactions short. Persist a reservation before a possible external effect and record a verified outcome before returning success. Do not hold an open database transaction across network or daemon calls. Keep message bodies, rendered prompts, plaintext client credentials and retry queues out of durable coordination state. Keep instance-specific caller traces, keys and local settings in private [plugin state](../../../src/houmao/gateway/plugins/contracts.py). Clients need no shared directory or public database access.

### 6. Derive Chat From Native Events

| Gateway operation | Stock API | Houmao responsibility |
| --- | --- | --- |
| Members and recovery | `actor_list`, `group_show` | Verify scope and registration, hide private fields |
| Send and reply | `message_send`, `reply` | Supply Actor, explicit audience, native mode, parent and opaque `client_id` |
| Inbox and history | `events_stream`, `ledger_search`, `message_history` | Reconcile arrivals, validate visibility, serve bounded results |
| Progress | `ledger_statuses` | Combine native facts with separate Houmao observations |
| Deferred Mail | `inbox_peek`, `inbox_read`, `message_history` | Serialize both client types and expose uncertainty |

The initiating client records a fresh operation ID before submitting a write. The CCCC gateway reserves that ID and a normalized request digest scoped to the binding, enrollment and original caller. Map it to an opaque stable native `client_id` unique to that scope. Reuse the confirmed decision for the same input. Conflicting reuse fails. Upstream [deduplicates by key](https://github.com/ChesterRa/cccc/blob/v0.4.85/crates/cccc-daemon/src/ops/message_idempotency.rs) and cannot enforce all Houmao request comparisons. After a lost response, match authorized native history against the key, sender, mode, body digest, recipients and parent. Return unknown on incomplete evidence. Never reissue a mutation during reconciliation. Use `houmao-mgr agents self operations reconcile OP` or `houmao-cccc --profile NAME chat reconcile OP` under the original authority. A fresh proof can inspect an earlier operation without replaying its request.

For both clients' fanout resolve selectors to concrete IDs once, exclude self, and save the intended registration set before I/O. Correlate each entry with the committed event and ledger registration boundaries. Check for concurrent roster changes. Native sends have no atomic expected-generation argument. A race may make the write uncertain. Never grant a new registration the old registration's rights. For external role-based sends, use verified routing and Actor history. If the original audience cannot be established, report incomplete coverage. Never infer historical recipients solely from today's roster.

Use a recorded enrollment boundary for new bindings. Earlier chat remains available through authorized history. Resume existing bindings from their durable cursor. Use the [best-effort stream](https://github.com/ChesterRa/cccc/blob/v0.4.85/crates/cccc-daemon/src/server_events_stream.rs) as a wake-up hint. Reconcile in native append order with bounded [ledger pages](https://github.com/ChesterRa/cccc/blob/v0.4.85/crates/cccc-daemon/src/ops/messaging_query.rs) after the last committed ID on startup, reconnect, periodic checks and explicit reads. Filter every result by generation, native visibility, audience and mode. A literal `to` filter alone misses selectors. Commit deduplicated entries and cursor advancement together. A stale anchor, oversized frame or gap stops advancement and makes counts incomplete. Never turn missing history into a zero count.

Fetch original text through exact `message_history` lookup and verify the complete ID. Page the gateway result within limits. Native IPC can return a whole event, so enforce a finite frame limit and report oversized data explicitly. Keep exact bytes, preview and checksum semantics. The CCCC gateway commits a silent acknowledgment against one recipient row and exposes the new count to both clients. It leaves native Mail, other recipients and the chat transcript untouched.

### 7. Reserve Automatic Delivery for Managed Clients

The service grants one renewable, time-bounded managed notice lease per registration. Issue a fresh epoch on acquisition and retire old authority on release, expiry, revocation or service restart. Reject competing live holders and outdated observations, dispatch starts and settlements. An expired worker must stop before dispatch. An uncertain start survives the worker. Client disconnect does not erase notification history.

Push subscribers receive only scoped count and watermark metadata from the service. Scheduled pull queries the same view. The plugin retains [notice timing](../../../packages/houmao-cccc/src/houmao_cccc/notice.py), host readiness and fixed guide rendering. Before ordinary admission, obtain the service's durable start decision for the current count, lease epoch, dispatch ID and arrival watermark. Suppress a drained inbox, including after a profile ACK. Acknowledge possible changes after that snapshot by refreshing the next inbox query.

Record each handoff as confirmed, definitively unsent or uncertain. Suppress repeats after possible exposure. Allow a new arrival or explicit sender-authorized retry under the existing duplicate-consent rules. A retry requests another notice without sending a second native message. Handle Mail notices separately with immediate ordinary admission. A profile neither starts a worker nor acquires a notice lease.

The service combines registration-scoped Houmao evidence with actual `ledger_statuses` facts. Keep notice, retrieval, acknowledgment, queue, verified presentation, processing and native reply evidence distinct. A profile read establishes no model input. Use stable evidence IDs and report missing evidence as unknown. Record no vendor messages, synthetic runtime acceptance or `event_append` calls. Retire the separate progress adapter after qualification.

### 8. Bound the Mail Guarantee

Stock [Mail reads](https://github.com/ChesterRa/cccc/blob/v0.4.85/crates/cccc-daemon/src/ops/messaging_inbox.rs) atomically consume a count-limited prefix. The API has no caller operation ID, expected-cursor condition or response-byte limit. Serialize managed and profile consumers at the CCCC gateway by registration, independently of notice leases. Reserve the operation for the original caller before mutation. Compare the expected cursor with a fresh peek. Preflight the largest complete prefix fitting the response budget. Record its IDs, boundary and request digest. Return a durable empty decision without a consuming call for an empty prefix. Refuse an oversized first item.

Submit at most one `inbox_read` for the exact fitting count. Validate returned IDs and cursor before declaring success. Persist the verified receipt before returning it. An interruption between native commit and service recording can leave an unknown decision. A competing native client can change the prefix and even cause an unplanned advance. Surface possible consumption and current observations. Never infer ownership from cursor movement alone, silently truncate a committed read or retry automatically. Block both client types on an unresolved read. Support read-only receipt lookup by the original caller with `cccc-mail receipt OP` or profile `mail receipt OP`. Only an operator with separate recovery authority may release a blocked reservation after verifying the current boundary and that the original request can no longer execute. Preserve the unknown decision for the original ID. Keep non-consuming history access and independent, immediate Mail notices available.

## Risks / Trade-offs

- **A privileged central service** → Restrict operations to a typed allowlist, bind every call to an enrollment and active registration, and isolate native access operationally. Treat possession of a client key as control of that enrollment only.
- **A shared outage** → Keep agent gateway health and unrelated operations available. Use bounded reconnect and explicit outcome reconciliation. Report unavailability to standalone clients without starting a substitute service.
- **Stale managed work** → Fence notice authority and check current membership. A crash after a recorded start can leave uncertain coverage. Preserve it to prevent unintended duplicate prompts.
- **Stock lifecycle or schema drift** → Run the passive Actor tests first and repeat compatibility checks on each candidate upstream release.
- **Incomplete evidence** → Keep unknown states visible. Test lost responses, registration churn, stream overflow, interrupted local transactions and direct native Mail reads.
- **Overlapping specs** → Reconcile the completed, unarchived [inbox change](https://github.com/igamenovoer/houmao/blob/1ed5f363626370df78748f114c8dbbc3fd1287da/openspec/changes/replace-cccc-chat-prompts-with-inbox-notices/proposal.md) before syncing these deltas. Preserve the newer managed commands and avoid restoring the older receiver assumptions.

## Migration Plan

1. Qualify the stock binary and passive membership in isolation. Test both clients under different OS users and across HTTPS. Record the version, binary identity, IPC and service capabilities, evidence and any unexecuted cases.
2. Install matching wheels independently. Configure one CCCC gateway, private IPC, client-facing credentials and operator-controlled native access. Enroll each managed plugin and profile separately. Verify identity and permissions without starting notice intake.
3. Stop patched intake and direct claims before enabling production clients. Record the initial enrollment boundary, preserve native Mail cursors and rotate client configuration to the shared service. Recreate profile handles through authorized history. Never send receiver grants to the new service.
4. Verify mixed-client traffic, notification recovery and Mail receipts before removing the patched build and progress service. Preserve prior qualification evidence as historical.
5. For rollback, stop new traffic, preserve service and native state and reconcile uncertain operations. Restore a matched previous deployment only with its consistent pre-cutover snapshot. After new writes, prefer forward repair. Never reset cursors or replay history to simulate continuity.
