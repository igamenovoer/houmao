# CCCC Chat and Deferred Mail

The core `Houmao` distribution bundles the `houmao-cccc-gateway` service, the `houmao-cccc` standalone client, and the `cccc` agent gateway plugin (`uv tool install houmao` installs all four CLIs and plugin entry points in one shared environment). Installation alone starts nothing and leaves CCCC inactive unless explicitly configured. Run the service in CCCC's trusted domain. Its private Unix socket connection reaches an unmodified CCCC daemon. Each enrolled client has a fixed Group, Actor and registration generation. The service authenticates and authorizes every operation.

If you upgrade an environment that previously installed the retired standalone `houmao-cccc` package alongside `houmao`, uninstall `houmao-cccc` (`pip uninstall houmao-cccc`) or run `uv tool install --reinstall houmao` so only the bundled `Houmao` entry points remain registered.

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

Managed calls require a live owning agent gateway and verified caller proof. An anonymous caller admitted by an open agent gateway cannot use the plugin to act as its owner. A bare launch has no managed CCCC operations. A dead managed gateway requires recovery with `agents single ... restart`.

## Standalone Profiles

An independently launched agent or script can use `houmao-cccc --profile NAME` without an agent gateway. The profile selects the shared service endpoint, expected registration and private credential reference. An operator enrolls this client separately. See [Live Administration and Enrollment](#live-administration-and-enrollment).

Profiles live in `$XDG_CONFIG_HOME/houmao/cccc/profiles/NAME.json`, defaulting to `~/.config/houmao/cccc/profiles/NAME.json`. An explicit `HOUMAO_CCCC_PROFILE_DIR` selects another directory. Use owner-private files. A schema-version 2 profile contains `agent_id`, `endpoint`, `service_id`, `binding_id`, `group_id`, `group_generation`, `actor_id`, `actor_generation` and an absolute `credential_ref`. The referenced private JSON contains the enrollment and signing credential exported for that same binding. Keep native CCCC credentials and socket paths out of profiles.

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

## Service Startup and Durable Authority

`houmao-cccc-gateway` accepts individual deployment flags or a strict YAML mapping through `--config PATH`. Defaults apply first, YAML second and explicit CLI values last. Supported fields are `cccc_home`, `state_dir`, `host`, `port`, `base_path`, `max_request_bytes` and `admin_keys`. Repeatable CLI `--admin-key NAME=OPENSSH_PUBLIC_KEY` replaces the YAML key list completely. YAML keys contain `principal` and `public_key`. Quote OpenSSH public key lines. Duplicate fields, unknown fields, invalid or duplicate keys and legacy combined documents fail before publication.

Supply absolute `cccc_home` and `state_dir` paths. The default listener is `127.0.0.1:8850` with no base prefix. The request limit defaults to 1,048,576 bytes and accepts values from 1 through 4,194,304. `<state_dir>/service.json` is an owner-private, generated snapshot of resolved deployment settings and public service identity. It contains no signing secret, seed keys, roster, binding or client records. Requests never reload it. Editing or deleting it changes no live behavior. Restart regenerates it from startup inputs and SQLite.

The private `coordination.sqlite3` database stores stable service identity and signer, explicit roster initialization, access and roster revisions, open epoch, administrator memberships, bindings, client grants and revocations, audit entries and coordination history. Keep its sidecars, backups, installation markers and matching CCCC state private. A missing, corrupt, incompatible or inconsistent authority fails closed. An installation lock prevents competing coordinators. A fresh database records the whole seed or a verified empty roster before accepting traffic. Restart honors the retained roster. A supplied seed never restores removed keys. A nonempty seed against a retained empty roster fails startup and requires a deliberate restart without that seed.

Legacy combined JSON and unversioned databases require an explicit cutover. Stop the earlier service and retain a matched private backup before choosing a new state directory. Recreate bindings and enroll public client keys through the running API. A fresh service has a new history boundary. See the [deployment procedure](../../../examples/cccc-gateway/README.md).

## Administrator Admission

A verified empty roster allows anyone who reaches the service to use every admin read and write, including enrolling their own clients. Open access records anonymous provenance and creates no administrator membership. First online admin registration requires possession of the proposed key. A nonempty roster protects every admin resource with a current administrator proof. Invalid supplied proof fails in either mode without an unsigned retry.

The first admin changes admission immediately. Client grants, proofs, sessions and leases survive the transition. Removing the last admin immediately reopens administration. Removed admin keys and requests from an earlier open epoch retain no authority. Recovery operators, managed clients, standalone clients and administrators of an agent gateway obtain no implicit service administration rights.

Public `GET /v1/cccc/identity` exposes service ID, protocol and listener incarnation. Public `POST /v1/cccc/admin-challenge` issues only a bounded, service-signed challenge. Neither endpoint exposes membership lists, bindings, clients or grants. Every route includes the configured `base_path` prefix.

### Request Proof

Select an explicit endpoint and service public key through a trusted channel. Numeric loopback HTTP and verified HTTPS are supported. Clients refuse redirects, unexpected service pins and failed certificate validation. An admin client can operate without any Group, Actor or enrolled client.

Send `POST /v1/cccc/admin-challenge` with a JSON object containing `purpose`, `public_key` (the raw Ed25519 key as canonical base64) and `target`. The target contains `method`, full `path`, exact `query` and hexadecimal `body_sha256` of the transmitted bytes. Include `expected_revision` in that query for writes. The purposes are `houmao-cccc-first-admin-v1` for first registration and `houmao-cccc-admin-v1` for keyed administration. Ordinary Actor proofs use `houmao-cccc-request-v1` and cannot authorize administration.

The key fingerprint (`key_id`) is the lowercase hexadecimal SHA-256 digest of the decoded 32-byte public key. The returned `challenge` binds the purpose, service ID, listener incarnation, key fingerprint, roster revision, nonce, expiry and exact target. Its `signature` covers the canonical object `{"purpose":"houmao-cccc-challenge-v1","challenge":CHALLENGE}`. Verify that signature with the pinned service public key and compare all selected request fields before signing. Sign the complete canonical challenge with the local admin signer. Send `X-Houmao-CCCC-Proof` as JSON containing its `nonce` and the base64 `signature`. Each nonce is consumed once. Expired, replayed, wrong-purpose or retargeted proofs fail. First registration also binds the candidate label and public key through the exact request body digest.

The HTTP CLI performs these steps for signed calls and verifies the listener pin even for an unsigned open call. No operation consults ambient credentials or retries an alternate endpoint.

### Resource Table

The table uses paths relative to `<base_path>/v1/cccc/admin`. Every row uses the same admission check. Every mutation requires query parameter `expected_revision=N` and rechecks admission and revision in its commit transaction. Native checks run before that short transaction.

| Method | Resource | Request or Effect |
| --- | --- | --- |
| GET | `/status` | Service ID, mode, access revision, roster revision and counts |
| GET | `/keys` | Bounded administrator fingerprint and principal list |
| POST | `/keys` | `principal` and OpenSSH `public_key`, first-key possession proof in open mode |
| DELETE | `/keys/{key_id}` | Remove one administrator, including the signing administrator |
| GET | `/bindings` | Bounded binding list with pinned native generations and status |
| POST | `/bindings` | `binding_id`, owner `agent_id`, `group_id`, `actor_id`, optional expected generations |
| DELETE | `/bindings/{binding_id}` | Retire binding and dependent client authority, retain coordination history |
| GET | `/clients` | Bounded enrollment list with public identity, grants, revision and status |
| POST | `/clients` | `enrollment_id`, `principal_id`, `client_type`, `binding_id`, OpenSSH `public_key`, `actions` |
| PUT | `/clients/{id}/permissions` | Replace the complete `actions` list |
| PUT | `/clients/{id}/key` | Replace OpenSSH `public_key` and return a public descriptor |
| DELETE | `/clients/{id}` | Revoke enrollment and retain identity history |

List responses contain `items`, the current `revision` and optional `next_cursor`. Supply that opaque value as `cursor` for another page. The default `limit` is 50, with a range of 1 through 100. A changed revision requires a new listing. Status and writes report `mode` and `revision`. Counts and lists include retired bindings and revoked clients. Select fresh IDs for new bindings and enrollments. A previously used client key cannot be reassigned. Client enrollment and rotation return a public descriptor containing service ID and public key, binding and generations, enrollment ID, principal, client type, grants and key fingerprint. Import it with the matching local signer and explicitly selected service and binding. The service never distributes a client signing secret. See [Live Administration and Enrollment](#live-administration-and-enrollment).

Each committed mutation advances the access revision and appends a sanitized audit record atomically. Admin changes also advance the roster revision. Client traffic does not compete for the access revision. A stale writer receives a conflict and has no partial effect. Inspect the affected resource and revision after a lost response. Retrying requires a fresh decision against current state.

### Errors and Disclosure

| HTTP Status | Meaning |
| --- | --- |
| 401 | Required proof is absent, malformed, expired, replayed or invalid |
| 403 | Verified key lacks current authority or enrolled client lacks an action |
| 409 | Expected revision, first-registration race or immutable identity conflicts |
| 422 | Invalid fields, keys, client type, grant or resource input |
| 503 | Required durable authority or upstream state is unavailable |

Unauthorized reads expose no administrator, client, binding or grant list. Public responses, errors, audit records and diagnostics omit private signing keys, private paths, reusable proofs and message bodies. Only an authorized admin key list exposes roster members. A client read remains limited to its enrolled registration and exact grants in both admin modes.

## Live Administration and Enrollment

Administration uses the selected endpoint and public service pin obtained through a trusted operator channel. Numeric loopback HTTP and verified remote HTTPS are supported, and redirects fail. The administrative CLI needs no service files or native CCCC access. A signer file is a private local JSON object containing `private_key`, generated by the same local key command used for clients.

```bash
houmao-cccc key generate --output "$PWD/admin-signer.json"
ADMIN_PUBLIC_KEY=$(houmao-cccc key export --signer "$PWD/admin-signer.json" | jq -er .public_key)
REVISION=$(houmao-cccc-gateway admin --endpoint "$ENDPOINT" --service-id "$SERVICE_ID" --service-public-key "$SERVICE_KEY" status | jq -er .revision)
houmao-cccc-gateway admin --endpoint "$ENDPOINT" --service-id "$SERVICE_ID" --service-public-key "$SERVICE_KEY" --signer "$PWD/admin-signer.json" keys add --first --principal administrator --public-key "$ADMIN_PUBLIC_KEY" --expected-revision "$REVISION"
```

Omit `--signer` for unsigned calls while open. After first registration, review the existing clients and their grants with `clients list`. Use `--signer` for every keyed request and `--ca-bundle PATH` for a private HTTPS trust root. Every write requires the current `--expected-revision`. A conflict requires inspecting status and the affected resource before deciding on another write. A lost response has the same inspection requirement.

`keys list`, `keys add` and `keys remove ID` manage administrators. `bindings list`, `bindings create --data PATH` and `bindings retire ID` manage bindings. `clients list`, `clients enroll --data PATH`, `clients permissions ID --action ACTION`, `clients rotate ID --public-key OPENSSH` and `clients revoke ID` manage client access. List commands accept `--cursor` and `--limit`. Permission replacement accepts repeatable `--action` and replaces the complete grant set. Omitting it removes every grant. Each write also needs `--expected-revision N`.

A binding creation document contains `binding_id`, `agent_id` (the Houmao owner), `group_id` and `actor_id`. Optional `group_generation` and `actor_generation` assert expected generations. CCCC must already contain an eligible passive Actor. Binding creation never provisions native membership. Retirement disables dependent access while preserving coordination history. Reactivating the same owner and registration retains its observation boundary and needs fresh client enrollment.

A client enrollment document contains `enrollment_id`, `principal_id`, `client_type`, `binding_id`, an OpenSSH `public_key` and an explicit `actions` list. Generate the client signer on the client host, send its public key to an authorized administrator and return the resulting public descriptor to the client. Rotation retains principal, type, binding and receipt identity. Revocation retains enrollment history. Neither client enrollment nor an ordinary profile command creates admin membership.

The shared catalog in `service_protocol.actions_for()` defines valid grants. Common chat grants include `binding`, `capabilities`, `members`, `chat.history`, `chat.send`, `chat.reply`, `chat.reconcile`, `chat.retry`, `chat.deliveries`, `chat.inbox.status`, `chat.inbox.list`, `chat.inbox.details`, `chat.inbox.ack`, `progress.status` and `progress.inspect`. Mail grants include `mail.send`, `mail.reply`, `mail.peek`, `mail.cursor`, `mail.history`, `mail.read` and `mail.read-receipts`. Managed clients alone may receive `lease.acquire`, `lease.renew`, `lease.release`, `lease.notice.next`, `lease.outcome`, `lease.stream`, `chat.notice.start`, `chat.notice.settle` and `progress.observations`. Standalone clients alone may receive `chat.handle` and `mail.handle`. Recovery operators alone may receive `mail.recover`. Every operation still needs its exact grant.

```bash
houmao-cccc key generate --output "$PWD/client-signer.json"
houmao-cccc key export --signer "$PWD/client-signer.json"
# The administrator enrolls that public key and returns the .descriptor object as descriptor.json.
houmao-cccc credential import --signer "$PWD/client-signer.json" --descriptor descriptor.json --endpoint "$ENDPOINT" --service-id "$SERVICE_ID" --service-public-key "$SERVICE_KEY" --binding-id "$BINDING_ID" --output "$PWD/credential.json" --profile-output "$PWD/researcher.json"
HOUMAO_CCCC_PROFILE_DIR="$PWD" houmao-cccc --profile researcher binding
```

Descriptor import checks the intended service ID, service public key, binding ID and matching local signer before creating private files. It can create a standalone or recovery operator profile with `--profile-output`. Omit that option when preparing a managed credential. Point the managed plugin's credential reference to the resulting private credential and supply its matching public binding configuration.

Access changes take effect on the running service. A superseded client key loses outstanding proofs and subscriptions. Withdrawn grants cannot authorize a later handoff or stream disclosure. Other enrollments retain their access, including peers on the same Actor. Reconcile existing operation receipts with the current key and grants. An uncertain native action needs operator reconciliation under its original operation ID. The separate gateway `--recover` operation requires an enrolled recovery operator credential and `mail.recover`.
