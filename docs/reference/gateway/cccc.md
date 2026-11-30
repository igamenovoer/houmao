# Managed CCCC Chat

Install the optional `houmao-cccc` distribution with Houmao. Select the Actor, Group, grant file, and named instance when launching its owner. A gateway starts with the managed agent by default. An explicit bare launch leaves chat unavailable. The gateway verifies its original registration on recovery. Full relaunch rotates the signing key. [Installation and launch](../../../examples/cccc-gateway/README.md)

## Discover and Select a Group

```bash
houmao-mgr agents self --help
houmao-mgr agents self chat send --help
houmao-mgr agents self capabilities
houmao-mgr agents self chat --instance team members
```

Choose one visible instance on the chat group. A message handle selects its issuing instance implicitly. For a fresh list or send, an unqualified command requires exactly one permitted instance. `chat members` lists public Actor IDs. Use ordinary email for inbox addresses and selected-agent work submission for Houmao agent IDs.

## Read and Respond

The gateway prefix is `/v1/plugins/{instance}/chat`. For `HANDLE`, use the value returned by the owner gateway. A stale handle calls for a fresh selection from authorized history.

| Manager leaf after `agents self chat` | Method and relative path | Returned information |
| --- | --- | --- |
| members | GET /members | Addressable Actor metadata |
| inbox | GET /inbox | Unread addressed previews |
| history | GET /history | Actor-visible chat previews |
| preview HANDLE | GET /messages/{handle} | One preview |
| get-body HANDLE | GET /messages/{handle}/body | Original UTF-8 body |
| send --to ACTOR --text TEXT | POST /messages | Storage status, handle, operation ID |
| reply HANDLE --text TEXT | POST /messages/{handle}/replies | Linked child receipt |
| mark-read HANDLE | PUT /messages/{handle}/read | Read status |
| mark-processed HANDLE | PUT /messages/{handle}/processed | Processing status |
| progress HANDLE | GET /messages/{handle}/progress | Authorized recipient and attempt facts |

Message content has three return classes. A **preview** includes the first 50 Unicode code points, a truncation flag, and the lowercase MD5 of the complete original UTF-8 text. A **body** contains every original byte, including CRLF, combining forms, and trailing whitespace. A **status-only** response contains an operation result and its safe references. Sender identity, handles, and registration scope establish authority independently of the checksum.

```bash
houmao-mgr agents self chat --instance team inbox --limit 5
houmao-mgr agents self chat get-body "$HANDLE" > message.txt
md5sum message.txt
houmao-mgr --print-json agents self chat get-body "$HANDLE"
houmao-mgr agents self chat reply "$HANDLE" --text 'I verified the result.'
houmao-mgr agents self chat mark-read "$HANDLE"
```

The client stages and checks a full read before writing stdout. Plain and fancy output have identical bytes. JSON contains `handle`, `body_md5` and `body`. A preview or file export alone provides no evidence that a model received the full message. Exact native inference evidence can establish presentation for a supported backend.

## Send and Reconcile

Repeat `--to` for multiple Actors and add `--request-reply` for a conversational response. Replying to a broadcast addresses the original author through its native parent. The manager records a new operation ID for every send or reply. A raw integration supplies the ID inside its signed JSON request.

```bash
houmao-mgr agents self chat --instance team send --to "$ACTOR" --request-reply --text 'Please review this result.'
houmao-mgr agents self operations reconcile "$OPERATION_ID"
```

If the reply to a write is lost, reconcile under the original caller. The gateway checks its private trace and bounded Actor-authorized native history. A stored decision returns a fresh handle. Incomplete evidence returns an unknown outcome. Reconciliation performs only reads against the receiver.

## Receive Notices and Inspect Progress

Push ASAP makes an unread-count notice eligible as soon as the gateway observes an arrival. Timed push waits for the quiet interval after the last arrival or the maximum wait after the first, whichever comes first. If the body stays busy, the gateway coalesces pending arrivals and refreshes the count at its next ordinary admission opportunity. A zero count suppresses the notice. An unchanged backlog already covered by a confirmed notice stays quiet. Times are in seconds. Use `quiet_interval` and `max_wait` for `batch`, and set them to null when clearing an existing timed-push configuration.

`GET /v1/plugins/NAME/delivery` reports the settings revision, desired and effective settings, and transition state. An authorized caller can `PUT` the current revision and a complete `settings` object. The management action is `plugin.cccc.delivery.update`; read access uses `plugin.cccc.delivery.read`.

```json
{
  "revision": 0,
  "settings": {
    "transport": "push",
    "push_policy": "batch",
    "quiet_interval": 2.0,
    "max_wait": 8.0
  }
}
```

For pull, use `transport: pull` and a positive `pull_interval` (default one second). Each poll observes the current unread count and latest arrival sequence. Set `push_policy`, `quiet_interval`, and `max_wait` to null when a launch override replaces retained push settings with pull. A policy edit closes the open push window. A transport edit reports `applying` while the previous lease retires, then `active` after the replacement begins intake. Runtime edits apply to the current gateway run. Inbox listing and detail reads can run immediately under either policy.

The gateway emits a count with its installed inbox commands. Reading and replying preserve unread state. `chat mark-read HANDLE` changes the addressed copy. `chat mark-processed HANDLE` records the recipient’s processing report. `chat progress HANDLE --recipient ACTOR` shows the visible recipient’s status, coverage and delivery attempts. Native retrieval, a queued notice, model presentation, processing, and a substantive native reply are separate observations.

Investigators can use the separately authorized `GET /v1/plugins/{instance}/messages/{handle}/trace` operation. Deliberate sender-authorized redelivery uses `POST /v1/plugins/{instance}/chat/retry`. Supply the current `expected_binding_id`, the addressed `actor_ids`, and either a message `handle` or an existing scoped `event_ref`. Explicit integrations use `houmao-mgr internals gateway call` with an independently verified gateway base URL. [Signed gateway calls](operations/access.md)

## Explicit Direct Profiles

`houmao-cccc --direct-profile PATH` selects the native Actor client. Use an explicit `--agent-id` outside a managed runtime. Direct pull returns native claims whose handles and lease belong to that client. The managed agent reads its gateway inbox. [Direct examples](../../../packages/houmao-cccc/README.md) · [Deferred Mail](cccc-mail.md)
