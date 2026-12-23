# CCCC Chat and Deferred Mail

The optional `houmao-cccc` wheel supplies a shared `houmao-cccc-gateway` service and two clients. Run the service in CCCC's trusted domain. Its private Unix socket connection reaches an unmodified CCCC daemon. Each enrolled client has a fixed Group, Actor and registration generation. The service authenticates and authorizes every operation.

## Managed Commands

A selected agent gateway plugin connects outbound to the CCCC gateway. It verifies the owner, manages a notification lease and applies ordinary agent readiness. Count-only prompts describe how to list and open unread messages. [Installation and Launch](../../../examples/cccc-gateway/README.md)

```bash
houmao-mgr agents self chat --instance team members
houmao-mgr agents self chat --instance team send --to reviewer --text 'Please review the result.'
houmao-mgr agents self chat inbox
houmao-mgr agents self chat get-body "$HANDLE" > message.txt
houmao-mgr agents self chat reply "$HANDLE" --text 'Reviewed.'
houmao-mgr agents self chat mark-read "$HANDLE"
houmao-mgr agents self chat progress "$HANDLE" --recipient reviewer
```

A handle selects its issuing instance. Use an explicit `--instance NAME` for a fresh operation when several instances are configured. The agent gateway HTTP prefix remains `/v1/plugins/{instance}/chat`.

| Command | HTTP Operation | Result |
| --- | --- | --- |
| `members` | `GET /members` | Public Actor membership |
| `inbox` | `GET /inbox` | Addressed unread previews |
| `history` | `GET /history` | Non-consuming visible previews |
| `preview HANDLE` | `GET /messages/{handle}` | Preview and full-body digest |
| `get-body HANDLE` | `GET /messages/{handle}/body` | Exact original UTF-8 bytes |
| `send --to ACTOR --text TEXT` | `POST /messages` | Status, handle and operation ID |
| `reply HANDLE --text TEXT` | `POST /messages/{handle}/replies` | Status and linked child handle |
| `mark-read HANDLE` | `PUT /messages/{handle}/read` | Silent per-message acknowledgment |
| `mark-processed HANDLE` | `PUT /messages/{handle}/processed` | Verified self-reported processing |
| `progress HANDLE` | `GET /messages/{handle}/progress` | Scoped status evidence |

Managed calls require a live owning agent gateway and verified caller proof. An anonymous caller admitted by an open agent gateway cannot use the plugin to act as its owner. A bare launch has no managed CCCC operations. A dead managed gateway requires its supported relaunch procedure.

## Standalone Profiles

An independently launched agent or script can use `houmao-cccc --profile NAME` without an agent gateway. The profile selects the shared service endpoint, expected registration and private credential reference. An operator enrolls this client separately. [Profile Setup](../../../packages/houmao-cccc/README.md#standalone-profiles)

```bash
houmao-cccc --profile researcher chat members
houmao-cccc --profile researcher chat send --to reviewer --text 'Ready for review'
houmao-cccc --profile researcher chat inbox
houmao-cccc --profile researcher chat get-body "$HANDLE" > message.txt
houmao-cccc --profile researcher chat reply "$HANDLE" --text 'I will check it.'
houmao-cccc --profile researcher chat mark-read "$HANDLE"
houmao-cccc --profile researcher chat progress "$HANDLE"
houmao-cccc --profile researcher mail peek
houmao-cccc --profile researcher mail consume
```

Standalone handles survive separate CLI invocations until expiry or enrollment changes. Handles from another enrollment or a managed instance fail. Select the message from authorized inbox or history again to obtain a current handle. Standalone operations grant no automatic notifications, native socket access, agent readiness or managed processing attestations.

The legacy `--direct-profile` credential and `chat pull` claim workflow require fresh enrollment. Use explicit inbox reads and individual `mark-read` commands. The manager never falls back to a standalone profile after failure.

## Content and Evidence

Inbox and history show the first 50 Unicode code points without an added ellipsis. `preview_truncated` identifies longer bodies. `body_md5` is the MD5 of every original UTF-8 byte. Plain `get-body` output preserves trailing whitespace and newline presence. Status operations omit bodies and previews.

Listing, full retrieval and replying preserve unread state. `mark-read` clears one addressed copy in the shared service. The same decision appears to authorized managed and profile clients for that registration. It leaves the native Mail cursor unchanged. Deferred consumption uses a distinct explicit Mail operation. [Deferred Mail](cccc-mail.md)

Native CCCC delivery and reply facts remain separate from Houmao notification, retrieval, acknowledgment, queue, presentation and processing observations. A count notice confirms no per-message body presentation. A CLI read confirms no model input. Unavailable evidence is reported as unknown. Native CCCC participants see ordinary messages and replies without needing to understand Houmao metadata.

## Notifications

Only a managed client holds the renewable notification lease. Push observes scoped service updates. Scheduled pull refreshes the same registration state. ASAP and timed batch policy retain the ordinary readiness rules. Explicit inbox reads remain available during active turns and between polls.

A confirmed or possibly exposed notice suppresses automatic duplicate coverage. New arrivals can make a fresh count eligible. An authorized sender can explicitly request another eligible notice under duplicate-consent rules. Profile ACKs can drain the inbox and suppress a pending notice on its next refresh. Mail notices follow their separate immediate admission policy.

## Recovery

A client records an operation ID before submitting a mutation. An interrupted send may have committed. Reconcile under its original authority.

```bash
houmao-mgr agents self operations reconcile "$OPERATION_ID"
houmao-cccc --profile researcher chat reconcile "$OPERATION_ID"
houmao-cccc --profile researcher mail receipt "$OPERATION_ID"
```

Receipt lookup performs no mutation. Service or daemon outage leaves agent gateway health and other integrations usable. Missing shared coordination state requires operator recovery. Native history cannot reconstruct prior Houmao acknowledgments. A consuming read with uncertain completion blocks overlapping reads until reconciliation or a separately authorized operator establishes a safe boundary.

## Deployment and Compatibility

Run service and agents under separate OS accounts locally, or expose the CCCC gateway over verified HTTPS to other containers and hosts. All clients authenticate, including numeric loopback HTTP. Clients pin service and binding identity, reject redirects and use separately enrolled keys. Key rotation preserves registration state. Revocation ends that enrollment's authority and active lease.

The administrator controls permissions on CCCC's socket and home and access to its Web/admin listeners. These restrictions are advisory deployment guidance. Houmao neither modifies them nor guarantees protection if agents can reach CCCC directly. The shared service remains the identity boundary for Houmao requests.

Report the tested stock release, executable digest and IPC operations separately from client service protocol and Houmao gateway SDK compatibility. Historical reports using the patched receiver describe that earlier implementation. Qualification of a newer release must exercise real send, reply, history, cursor and restart behavior before declaring compatibility.
