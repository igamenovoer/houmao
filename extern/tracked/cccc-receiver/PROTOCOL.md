# CCCC External Receiver Protocol v2

This tracked compatibility patch extends CCCC `d12732ebd6dfdbc260a59a286bd5e510d04d4832`. It is a provider interface, not an MCP server installed into the agent body.

## Actor RPC

`POST /api/v1/external-receiver/v2/rpc`, with `Authorization: Bearer <normal-Actor-grant>` and JSON `{ "operation": "binding", "arguments": {} }`. Request bodies reject unknown envelope fields and each operation rejects unsupported argument fields. Success is `{ "ok": true, "result": {} }`; failure is `{ "ok": false, "error": { "code": "...", "message": "CCCC external receiver request failed", "retryable": false } }` with HTTP 401, 403, 409, 422, or 503. The exact RPC and stream paths use dedicated Actor-grant authentication. Other CCCC Web authentication and read-only guards retain their behavior.

| Operation | Arguments | Result |
| --- | --- | --- |
| `binding` | `{}` | `protocol_version: 2`, `group_id`, `actor_id`, `actor_generation` |
| `capabilities` | `{}` | `protocol_version`, `operations`, `features`, `limits`, `recipient_scope`, `mail: true` |
| `members` | `{}` | `members` with public `id`, `title`, `role`, `enabled`, `receive_status` |
| `lease.acquire` | `transport: pull or push`, `receiver: gateway or direct`, optional `max_offer_bytes`. A gateway also supplies `chat_contract: inbox_notices_v1` and `binding_tag`. | `lease_id`, integer `lease_generation`, `expires_in_seconds: 45` |
| `lease.renew` | `lease_id`, `lease_generation` | Refreshed lease fields |
| `lease.release` | `lease_id`, `lease_generation` | `released: true` |
| `lease.next` | Direct pull lease IDs, `limit`, `max_bytes`, optional `timeout_seconds` (0 to 20) | Ordered `offers`, a scoped `event_ref` per offer, and an exact direct `receipt` or null |
| `lease.notice.next` | Pull gateway lease IDs | `offer` or null for a typed deferred Mail notice |
| `lease.outcome` | Lease IDs, `attempt_id`, `outcome`, optional `retryable`, `error_code` | `settled`, `attempt_id`, `outcome` for a Mail notice |
| `chat.ack` | Direct `receipt` | `receipt`, `acknowledged`, exact `attempt_ids` |
| `chat.send` | `operation_id`, explicit `to` array, `text`, `mode` (`send` or `request_reply`) | `stored`, native `event`, `deliveries`, `duplicate` |
| `chat.reply` | `operation_id`, `event_id` or direct `event_ref`, `text`, optional `mode: send` | Same mutation result with native reply ancestry |
| `chat.retry` | `event_id`, explicit `actor_ids`, optional `allow_uncertain_retry` and managed sender `binding_tag` | Existing source event and independent recipient receipts |
| `chat.history` | `limit` (1 to 100), optional `before_event_id` or exact `event_id` or direct `event_ref`, optional `max_bytes` | Native `messages`, `has_more`. Exact lookup cannot mix filters. |
| `chat.deliveries` | `event_id`, optional `limit` (1 to 100, default 50) | `event_id`, newest-first `deliveries`, `has_more` |

A native CCCC chat event contains `id`, `kind`, `by`, `ts`, `group_id`, and `data` with text, original addressing, mode and reply ancestry. CCCC retains a single inbox entry per native event and recipient registration. The send or reply commits concrete recipient intents with the event. Recovery materializes that original fanout even if membership changes or the daemon stops before publishing its receiver state.

Delivery receipts preserve original attempt fields and provenance. `inbox_state` distinguishes `available_unread`, `available_read`, `retention_expired`, `retention_refused`, and `unknown`. The optional `retrieved` flag records a provider-served final details page for that entry. Notice evidence has `record_kind: notice` and a `notice` object with `dispatch_id`, `watermark`, and `outcome`. In these records, `state`, `retryable`, and `error_code` describe the notice attempt. Coverage is aggregate, so a confirmed notice cannot certify receipt of an individual body. Lookup orders the retained records newest first. It reports `has_more` when older results were omitted. No sender-visible result supplies another Actor’s unread count.

Managed retries supply the sender's current `binding_tag` and target eligible inbox notices. An unavailable managed recipient entry or missing notice returns `inbox_retry_conflict`. An already acknowledged entry returns its read state. Direct-profile retry requests omit the tag and can still request eligible direct re-offers.

Direct pulls retain their qualified content-bearing snapshots and explicit receipts. A direct offer carries the exact native event, sender, timestamp, mode and reply parent under an Actor-scoped temporary pull lease. The limits `max_batch_messages`, `max_batch_bytes`, and `max_event_bytes` bound direct pull. An oversized direct offer has a typed size failure and its retained body can still be opened in bounded pages by a qualified gateway. A direct acknowledgment can settle after its intake lease retires and marks only its exact recipient events read. Unacknowledged direct exposure becomes uncertain under the direct contract.

## Managed Chat Inbox and Notices (Patch 0005)

A managed gateway requires `capabilities.features.chat_inbox_notices_v1: true` and the complete operation set below. Acquire the appropriate gateway lease with a stable, 64-character lowercase SHA-256 `binding_tag` and `chat_contract: inbox_notices_v1`. The tag follows the managed owner, plugin instance, and logical binding across same-binding reattachments. Old gateway leases are retired at cutover. The provider rejects old body-bearing gateway selections with `receiver_incompatible`. The upgraded provider accepts a direct pull lease without gateway inbox arguments.

| Operation | Arguments | Result |
| --- | --- | --- |
| `chat.inbox.status` | Current gateway lease IDs and `binding_tag` | `unread_count`, `watermark`, `revision`, `covered_watermark`, `retry_pending` |
| `chat.inbox.list` | `binding_tag`, optional `cursor`, `limit`, `max_bytes`, `response_overhead_bytes`, `per_event_overhead_bytes` | `unread_count`, `messages` of `event_id`, `sender`, `timestamp`, `mode`, `body_bytes`, then `cursor` or null and `has_more` |
| `chat.inbox.details` | `binding_tag`, `event_id`, optional `cursor`, `max_bytes`, `response_overhead_bytes` | The selected header plus `text`, `reply_to`, `complete`, `cursor` or null and `receipt` or null |
| `chat.inbox.ack` | `binding_tag`, exact `receipt` | `event_id`, `acknowledged: true` |
| `chat.notice.start` | Current gateway lease IDs, `binding_tag`, fresh `dispatch_id`, `watermark` | Count snapshot and `dispatch_id`, `outcome` as `started`, `empty`, `covered` or `stale` |
| `chat.notice.settle` | Current gateway lease IDs, `binding_tag`, `dispatch_id`, `outcome`, optional `retryable`, `error_code` | Original `dispatch_id`, snapshot coverage and settled `outcome` |

Status reports the exact count of retained unread messages independently of response size. `watermark` is the highest original delivery sequence for the registration. `revision` advances on arrivals, read transitions, retention expiry, explicit sender retry, and notice settlement or recovery. Zero represents a registration with no known arrivals or a coverage boundary with no previous notice. A start validates the watermark against the current snapshot under the same state mutation boundary. It records the initial decision with a finite handoff deadline. Settlement records `accepted`, `deferred`, `refused`, `failed`, or `uncertain`. A known unsent notice can be settled as `deferred`, while possible native exposure settles as `uncertain`. Confirmed and possibly exposed watermarks cannot replay automatically. A scoped explicit sender retry of an eligible unread event can create a separate notice attempt. Every notice decision leaves message acknowledgment to the recipient.

The gateway read operations require the active gateway lease for the same Actor grant and logical binding. Listing returns headers only. The first page captures an upper sequence boundary, and its continuation selects later surviving unread headers in the same range. A fresh listing can see new arrivals. Details return just one event page at a valid UTF-8 boundary. Authorized history may open a visible ordinary chat event, while only an eligible addressed entry can issue a final-page receipt. Reading any page or replying leaves the entry unread. The provider validates scoped continuations and issues authenticated exact-event acknowledgment receipts. A retry of an already committed acknowledgment returns the same read state after restart or same-binding reattachment. The read transition decrements the count at most once.

The limits `max_inbox_messages: 100`, `default_inbox_messages: 10`, `max_inbox_bytes: 262144`, and `default_inbox_bytes: 8192` apply to managed reads. A request may tighten the byte cap. The provider budgets its complete encoded RPC response plus the advertised gateway projection reserves. An over-budget entry returns a bounded page or `content_limit` with an optional safe `minimum_bytes` if forward progress cannot fit. Invalid selection, expired cursors, and expired unsettled receipts return explicit errors and leave the inbox unchanged.

### Actor Push Stream

Use `GET /api/v1/external-receiver/v2/stream` with the selected Actor bearer and a current push gateway lease. Query fields are `lease_id`, `lease_generation`, `kind` (`chat_notice` or `mail_notice`), `limit`, `max_bytes`, and optional `after_sequence` (default zero). Stream limits cap count, encoded bytes, and lifetime. Mail and chat have separate credits. The response is newline-delimited JSON with `offer`, `heartbeat`, or terminal `error` records.

A `chat_notice` offer contains the same count snapshot as status, Actor and Group, Actor and lease generations, `kind: chat_notice`, and `sequence` equal to its revision. It carries zero per-message fields. Reopen the stream with the latest revision and recover current state through status after a disconnect. A scheduled pull gateway polls the same status. Its inbox details remain independently available between polls. The legacy gateway `lease.start`, `lease.settle`, `chat.gateway-read.claim`, and `chat.gateway-read.result` RPCs are retired.

### Cutover and Recovery

Stop the old gateway receivers and deploy matching provider and gateway builds. The first authoritative state access records the cutover for the receiver state file, retires old gateway leases, and imports each retained legacy pending or unstarted offer once per event and Actor generation. Prior acknowledged direct and gateway-tool reads and historical body handoffs retain their original provenance. Unresolved or failed legacy attempts retain their state and do not become fresh automatic notices. Explicit retention refusals and expiry remain visible. Use authorized history to inspect retained conversations.

The receiver state and native ledger must be backed up and restored together. The receiver state contains its independent acknowledgment and notice decisions and the secret used to authenticate its references. After inbox writes begin, preserve current data through a forward repair. Restoring only old receiver state could replay previously acknowledged work. The tracked patch manifest records all required source changes and testable qualification boundaries.

## Operator Provisioning

The following routes use existing CCCC Web operator authentication and never accept a normal Actor grant as operator authority, including on loopback:

- `POST /api/v1/external-receiver/v2/grants` with `group_id`, `actor_id`: explicitly converts an existing inactive/non-native Actor into a generic externally controlled receiver and returns `grant_id`, `token`, `group_id`, `actor_id`, `actor_generation`, `protocol_version`. Export the secret result directly to an owner-private credential file. Grant hashes, not plaintext tokens, are persisted by CCCC.
- `DELETE /api/v1/external-receiver/v2/grants/{grant_id}`: revoke the selected grant and its active lease.
- `POST /api/v1/external-receiver/v2/takeover` with `group_id`, `actor_id`: explicitly retire the current lease and fence old attempts so a replacement can acquire intake. It does not control the Houmao body or retry unsettled content.

For local passwordless Web administration, provide the selected Web origin header according to CCCC's existing CSRF policy. Normal plugin operations require only the private Actor credential document, never a management token. The plugin additionally validates its local document's agent ID and endpoint against its immutable owner binding.

## Deferred Mail Extension (Patch 0002)

Patch `0002-explicit-deferred-mail.patch` defines the qualified Mail cursor and read semantics. The v2 patch carries these operations under the same Actor grant. `capabilities` advertises `mail: true`, the six Mail operation names below, and `features` containing `mail_expected_cursor`, `mail_read_receipts`, `mail_read_crash_recovery`, and `mail_precommit_response_budget`, all `true`. Mail must remain unavailable when any required operation or feature is absent; ordinary CHAT remains usable against a CHAT-only provider.

The additional `limits` fields are `default_mail_messages: 50`, `max_mail_messages: 200`, `default_mail_response_bytes: 262144`, and `max_mail_response_bytes: 1048576`. CHAT keeps its existing 256 KiB response limit. Native event/cursor identifiers used in this extension are ASCII alphanumeric or `_.:-`, at most 512 bytes; an empty cursor means no previous read boundary. Caller operation IDs have at most 128 bytes.

| Operation | Arguments | Result |
| --- | --- | --- |
| `mail.send` | `operation_id`, explicit `to`, `text` | Native mutation result with forced `message_mode: mail`, `stored`, `duplicate`, `consumed: false` |
| `mail.reply` | `operation_id`, `event_id`, `text` | Same deferred result, preserving native `reply_to`; no cursor change |
| `mail.cursor` | `{}` | `cursor: {event_id, ts, updated_at}` |
| `mail.peek` | Optional `limit`, `max_bytes`, `response_overhead_bytes`, `per_event_overhead_bytes` | Complete leading `messages`, current `cursor`, `has_more`, `count_accuracy: bounded`, `consumed: false` |
| `mail.read` | `operation_id`, `expected_cursor` (native ID string), optional limits/reserves as for peek | Complete selected `messages`, committed `cursor`, `has_more`, `outcome`, and authoritative `receipt` |
| `mail.read-receipts` | `operation_id` | `{found: false, operation_id}` or `{found: true, receipt}` |

A receipt contains `operation_id`, `actor_generation`, `before_cursor`, `after_cursor`, `event_ids`, `outcome` (`consumed` or `empty`), and `read_event_id`. Read `outcome` is `consumed`, `empty`, or `already_completed`. Matching repeated operations return the original receipt with an empty `messages` array and `already_completed`, without observing or consuming the current pending batch. Their `has_more: false` describes no returned page and must not refresh a maintained inbox status. A missing receipt means the caller cannot establish a completed decision, rather than proving its request failed.

`limit` is an integer from 1 through 200. `max_bytes` is an integer from 1,024 through 1,048,576 and defaults to 262,144. Reserves are nonnegative integers up to 1,048,576. Before committing, the provider serializes the entire candidate `{ok: true, result: ...}` response, then adds `response_overhead_bytes + selected_message_count * per_event_overhead_bytes`. This sum must fit `max_bytes`. The plugin computes conservative reserves for its identity wrapper and signed event/cursor/read references before making the request. Both native message contents and receipt metadata count toward this budget. A count or byte limit selects a complete leading prefix; an oversized first item returns `content_limit` without writing a read decision or advancing the cursor. The provider never skips a large head item. Native exact CHAT history is the supported non-consuming content-recovery path when its own 256 KiB complete-response limit permits it; larger unsupported items remain visible errors.

Read decisions use CCCC's existing Group `read_cursors.json.lock`, shared with native `inbox_read`. Under that lock the provider recovers a previous pending marker, resolves an existing Actor-generation/operation ID, compares the expected native cursor, selects the complete bounded prefix, and commits its decision. Normalized fingerprints include effective cursor, count, byte limit, and reference reserves. A different cursor returns `cursor_conflict`; reusing an operation ID with different normalized inputs returns `operation_conflict`. Neither conflict consumes another batch.

The native pending marker includes the complete payload-free decision and exact read-fact identity. Appending and syncing the `mail.read` fact commits the operation; the fact embeds its original cursor boundaries, exact native event IDs, outcome, and fingerprint. Cursor publication and marker cleanup follow that commit. Recovery accepts only the matching fact and publishes its committed cursor, preserving the original receipt if interrupted before cursor publication. Empty reads also append a durable decision fact while retaining the current cursor. Decisions remain in the retained native ledger for the Actor registration lifetime, including archived ledger segments; no active receipt cache expires them or permits ID reuse. CCCC source, cursor state, and retained ledger must be backed up and restored together. Restoring cursor state independently of its committed facts is unsupported.

Native Mail notices include only pending metadata and use a separate typed intake path. Offers add `kind: mail_notice` and integer `pending_count`; existing scope/attempt/deadline fields remain present, `message_mode` is `send`, and `event_id` is the native notice ID. The plugin renders its own content-free gateway inspection guidance and ignores native notice text. A current gateway receiver lease makes an Actor eligible for the native scheduled notice policy without identifying its process as CCCC-managed or its body as idle. Defaults remain the 1,800-second delay and no periodic repeat. Notice refusal, reconnect, takeover, and outcome acknowledgement never consume Mail or replay the original notice. Offline/online email reminder policies remain independent.

Patch 0002 also validates `lease.next.timeout_seconds` strictly as a finite numeric value from 0 through 20. Boolean/string values and values outside this range fail before polling. No production fault-injection endpoint or environment switch is installed. Native Rust journal tests inject interruptions only in test builds; isolated HTTP recovery tests replay genuine committed crash images against a fresh real daemon.
