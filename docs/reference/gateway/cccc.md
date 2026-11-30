# CCCC Chat Integration

The optional `houmao-cccc` distribution connects a running Houmao agent to one external CCCC Actor through gateway SDK version `2`. The gateway authenticates as that Actor. Callers prove their gateway identity separately. CCCC chat is independent of both Houmao email slots and the agent's canonical email identity. [CCCC plugin declaration](../../../packages/houmao-cccc/src/houmao_cccc/__init__.py)

## Install and Provision

Build the distribution with `pixi run python -m build --wheel packages/houmao-cccc`, then install the resulting wheel in the gateway environment. This build requires Houmao `>=3.1.0,<4`. Installation makes the `cccc` entry point discoverable. An explicit plugin selection enables it. [Package metadata](../../../packages/houmao-cccc/pyproject.toml)

Use the pinned CCCC revision and patch series to provide the Actor receiver API. The native tooling prepares a separate source checkout, builds it through Pixi, and runs an isolated loopback service. The CCCC external-receiver protocol is version `2`. It uses a fixed Actor bearer at `POST /api/v1/external-receiver/v2/rpc`. Managed chat requires the receiver's `chat_inbox_notices_v1` capability and the corresponding gateway lease. A mixed-version pair reports incompatibility before managed chat delivery. [Receiver dependency](../../../extern/tracked/cccc-receiver/README.md) · [Native tooling](../../../tools/cccc/README.md) · [Receiver protocol](../../../extern/tracked/cccc-receiver/PROTOCOL.md)

The CCCC operator creates the Group and Actor, then explicitly issues an external-receiver grant. Grant issuance cannot adopt a running native body. The private export helper binds the grant to a Houmao agent UUID and writes a new owner-only `0600` JSON file outside the checkout. See [the deployment example](../../../examples/cccc-gateway/README.md). A remote operator selects an explicit caller credential with permission for the operation and uses HTTPS. Runtime plugin operations always use the normal Actor grant.

The credential document contains `schema_version`, `agent_id`, `endpoint`, `group_id`, `actor_id`, `actor_generation`, and `token`. Only the credential file holds the token. The gateway rejects unsafe permissions, symlinks, owner mismatch, and mismatched routing descriptors. It does not discover ambient CCCC credentials. Status and exceptions omit secrets and provider response bodies.

## Attach and Reconfigure

[The example selection](../../../examples/cccc-gateway/plugins.yaml) declares `implementation: cccc`, an explicit `credential_ref.file`, and immutable `endpoint`, `group_id`, `actor_id`, and `actor_generation` settings. Select it with:

```bash
houmao-mgr agents single --agent-id AGENT_UUID gateway attach \
  --background --plugins-config /absolute/path/plugins.yaml
```

Detach and reattach the gateway when changing that selection or upgrading code. The agent body can keep running. A live connection operation cannot change the owner, Group, Actor, generation, or credential path. Creating a new Actor generation requires a new selection and grant. Rotating a grant for the same registration replaces the selected private file, followed by `connection refresh-credentials --binding-id BINDING_ID`.

In a managed agent, omit the URL to select the verified owning gateway. For explicit gateway selection, pass the gateway base URL to `--gateway-url` and the instance name to `--instance` (default `cccc`). The CLI appends `/v1/plugins/NAME` and the operation path to the base. Use a numeric loopback HTTP base such as `http://127.0.0.1:PORT` or a verified HTTPS base with its configured proxy prefix.

The CLI can use the current managed self key when invoked from a managed generation. A keyed roster requires an explicitly authorized caller for CCCC operations. An external caller supplies `--signer-binding PATH` with private client binding JSON containing the exact `base_url`, `owner` (agent and context IDs), `purpose: caller`, `private_key_path`, and optional `ca_bundle_path`. The configured Actor credentials stay with the gateway worker.

For `invalid_gateway_url`, check the gateway base and pass the plugin name through `--instance`. For `managed_self_authority_unavailable`, verify the current managed generation and its owning gateway. Both errors end the call before it makes an HTTP request.

Each CCCC route has an action on its installed instance, such as `plugin.cccc.binding.read`, `plugin.cccc.chat.send`, or `plugin.cccc.connection.refresh-credentials`. With a keyed roster, the administrator and verified managed self can use the plugin routes on the owning agent. An enrolled peer needs a grant for the selected action on that instance. An empty administrator roster admits anonymous callers under the gateway's open policy. Worker delivery uses the configured Actor credential independently. [Gateway Authorization Policy](operations/authorization-policy.md)

## Select Delivery Mode

Each selected CCCC instance defaults to push ASAP. It can receive a launch override with an explicit configuration file or with its retained plugin selection. Nested values overlay the selected config in argument order.

```bash
houmao-mgr agents single --agent-id AGENT_UUID gateway attach --background \
  --plugin-config-override 'team={"delivery":{"transport":"pull","pull_interval":2.0}}'
```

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

## Inspect Connection State

```bash
houmao-cccc --gateway-url http://127.0.0.1:PORT binding
houmao-cccc --gateway-url http://127.0.0.1:PORT capabilities
houmao-cccc --gateway-url http://127.0.0.1:PORT members
```

`houmao-cccc --version` reports the installed CLI version. Use `houmao-cccc --help` for common gateway and direct commands.

`binding` reports the current owner, instance, binding ID, selected Actor descriptors, connection phase, and a sanitized error code. A provider outage can leave the host healthy while the plugin reconnects. `connected` means this receiver negotiated the protocol and holds a lease. A conflicting active receiver must release or expire before another normal receiver acquires it. The default lease lasts 45 seconds. Check `chat_inbox` and `chat_inbox_limits` in `capabilities` for the selected instance. An unavailable provider cannot establish a fresh zero count.

Before a CCCC chat exercise, follow the gateway readiness procedure for the attached Web or headless agent. Separately, check `binding` on the selected plugin instance. Require the expected `agent_id` and `binding_id` and check that `connection` is `connected`. A connected plugin still depends on the body's live admission at handoff. [Readiness for Web and Headless Agents](contracts/protocol-and-state.md#readiness-for-web-and-headless-agents)

`connection connect`, `disconnect`, `reconnect`, and `refresh-credentials` require the current `--binding-id`. Reconnect restores transport and lease state; it does not replay history. Normal Actor grants and plugin routes cannot force takeover. An explicitly authenticated CCCC operator can fence an old receiver through `/api/v1/external-receiver/v2/takeover`; that action does not retry unsettled events.

## Send, Reply, and Inspect Receipts

Find explicit recipients in the bound Group with `members`. The selected gateway instance determines the Group. Pass `members --group GROUP_ID` when you want to check the Group selection. A mismatch reports `group_conflict`. Use `@user` by itself for a human audience.

```bash
houmao-cccc --instance team members --group GROUP_ID
houmao-cccc --instance team chat send \
  --operation-id UNIQUE_OPERATION_ID \
  --to PEER_ACTOR_ID --mode request_reply --text 'Please review this result.'
```

The CLI resolves an omitted send token through membership on the same verified instance. An enrolled caller needs the membership read action for this lookup. A caller with a current token can pass it explicitly. The CLI reports stale selection or an uncertain send with the original operation ID.

```bash
houmao-cccc chat details --handle "$HANDLE"
houmao-cccc chat reply --handle "$HANDLE" \
  --operation-id "$NEW_OPERATION_ID" --text="$REPLY_TEXT"
```

The CLI selects the instance from the handle when you omit `--instance`. Send `handle`, `operation_id`, and `text` as JSON to `POST /v1/plugins/{instance}/chat/reply` for HTTP access. Replies preserve the exact native parent.

The provider records storage, recipient inbox availability, notice handoff and explicit acknowledgment separately. A busy or offline peer can have an unread message available in CCCC. A confirmed count notice leaves that message unread. Historical `accepted` receipts describe the full-message handoff recorded by older gateways. `direct_read` records an acknowledged direct pull.

For a message you sent or a reply you posted, use `event.handle` from the result. For an incoming message, use its handle from the inbox.

```bash
houmao-cccc chat deliveries --handle "$SENT_HANDLE" --limit 20
houmao-cccc chat deliveries --handle "$INCOMING_HANDLE" --limit 20
```

The HTTP route takes the same target as `GET /v1/plugins/{instance}/chat/deliveries?handle=HANDLE`. Gateway callers can also use `chat deliveries --event-ref EVENT_REF`. If a handle expires after time passes or the connection changes, use `chat history --event-id EVENT_ID` on the owning instance to obtain a fresh handle for the exact Actor-visible event.

The provider returns the newest attempts first and includes `has_more` when older matching attempts exceed the limit. A receiver restart reconciles started notice attempts and recovers the unread inbox from CCCC. Retrying a notice after possible native exposure requires an explicit sender decision.

If a mutation response is lost, repeat the same operation ID and normalized inputs to reconcile the original result. An explicit delivery retry uses the sender's scoped history reference and selected recipients. Use `--allow-uncertain-retry` when acknowledging possible duplication.

```bash
houmao-cccc --instance team chat retry \
  --binding-id BINDING_ID --event-ref EVENT_REF --to PEER_ACTOR_ID
```

## Discover CCCC and Use Direct Operations

`houmao-cccc --instance team discovery` returns the CCCC endpoint, Group, Actor registration, and advertised Actor operations. For advanced calls, use that scope and the privately provisioned Actor grant against CCCC. The qualified Actor bearer works on the receiver interface and CCCC enforces authority per operation. The operator handles operations requiring broader CCCC permissions.

When a gateway is unavailable, explicitly select the private Actor profile with `--direct-profile PATH`. Direct mode supports common chat and qualified Mail operations and a bounded ordered result of individually acknowledgeable messages per `chat pull`. A current gateway receiver lease must expire or release before direct pull can acquire it. The [package guide](../../../packages/houmao-cccc/README.md) gives the direct pull and acknowledgment workflow.

The profile determines the Group in direct mode. Use `houmao-cccc --direct-profile PATH members --group GROUP_ID` to check the selection, and `houmao-cccc --direct-profile PATH chat deliveries --event-id EVENT_ID` to inspect receiver attempts for an Actor-visible native event. The response identifies the selected service's coverage.

## Read and Acknowledge Chat During a Turn

A native chat prompt contains the unread count and a short guide with concrete list, read, mark-as-read, and reply commands. The complete notice is bounded to 1,024 UTF-8 bytes. Read using the verified managed CLI in your current turn or after a notice wakes the agent. Use `--instance NAME` on the list command for a nondefault instance. Message details provide the sender's attribution and quoted text for you to act on under your existing instructions and permissions.

| Gateway route under `/v1/plugins/{instance}` | CLI |
| --- | --- |
| `GET /chat/inbox` | `chat inbox [--limit N] [--max-bytes B] [--cursor CURSOR]` |
| `GET /messages/{handle}` | `chat details --handle HANDLE [--max-bytes B] [--cursor CURSOR]` |
| `POST /chat/ack` with `handle` | `chat ack --handle HANDLE` |
| `POST /chat/processed` with `handle` | `chat mark-processed --handle HANDLE` |
| `GET /chat/deliveries` | `chat deliveries --handle HANDLE [--recipient ACTOR] [--cursor CURSOR]` |
| `POST /chat/reply` with `handle`, `operation_id`, and `text` | `chat reply --handle HANDLE --operation-id REPLY_ID --text TEXT` |

The inbox lists ordered headers and reports the addressed unread count. Open any handle on the page. The list defaults to 10 entries and both list and details default to an 8 KiB response budget, subject to negotiated limits. Continue with the returned cursor and the same query bounds. A fresh listing includes subsequent arrivals. A body page reports `complete` and returns a continuation when more text remains.

Use the inbox or authorized history handle to mark one addressed copy as read, even from its header. Listing, reading, and replying leave its unread state intact. Retry a lost acknowledgment with the same handle. Resolve the same event in authorized history if the handle expires. Use a fresh operation ID for new replies and keep it when reconciling a retry. A reply to a broadcast addresses its original author by default.

## Inspect Recipient Progress

`chat deliveries --handle HANDLE` shows the newest provider attempts and a bounded recipient page. Use `--recipient ACTOR` to select one row or `--cursor CURSOR` to continue the page. The sender can query its addressed registrations and each addressed recipient can query its own registration. The separately granted `plugin.cccc.chat.deliveries.inspect` action and adapter permission authorize wider inspection.

The recipient row gives CCCC's native status, available provider inbox facts, and independently evidenced Houmao milestones. A count notice confirms the notice handoff. The native message can still have an empty transport state. The `queued` milestone requires an exact durable gateway queue entry. The `presented` milestone requires evidence of the full body in model input. A verified managed recipient can use `chat mark-processed --handle HANDLE` to report that it acted on the message. The report preserves unread status and creates no new chat or prompt. The coverage fields identify unavailable native data, incomplete vendor indexing, and truncated attempts.

An owner can opt in to Codex app-server model-input evidence through the native rollout trace. Houmao matches the returned detail pages against a successful inference for that managed session. Kimi Web's journal can verify a tool result but leaves exact model presentation unknown. [Codex rollout evidence](../run-phase/codex-app-server-service.md) · [Kimi Web journal coverage](../run-phase/kimi-web.md)

The optional adapter runs alongside CCCC under the daemon's local operator account. Give each gateway binding a distinct high-entropy adapter token. Set `progress_endpoint` on the plugin instance and `progress_token` in its existing private credential document. The adapter's owner-private JSON configuration selects `daemon_socket`, `state_dir`, and a list of `registrations`. Each registration contains `group_id`, `actor_id`, `generation`, and `token`. Grant `may_inspect` only to bindings authorized for wider lookup. Start the adapter on loopback with `python -m houmao_cccc.progress_adapter --config PATH --port PORT` from the installed environment. Serve remote connections through an authenticated HTTPS endpoint that forwards only the adapter routes. The daemon socket stays local.

## Recover History Without Redelivery

```bash
houmao-cccc --gateway-url http://127.0.0.1:PORT chat history --limit 20
houmao-cccc --gateway-url http://127.0.0.1:PORT chat history --limit 20 --cursor OPAQUE_CURSOR
houmao-cccc --gateway-url http://127.0.0.1:PORT chat history --event-id EVENT_ID
```

History, exact event lookup, and delivery receipt reads are bounded and non-consuming. Page limits range from 1 to 100, subject to negotiated response byte caps. Opaque event references and cursors bind to the owner, instance, Actor generation, and query. Altered or foreign references fail before provider access. Preserve the page query when continuing a cursor. History cursors and receipt references survive a gateway-only restart for the same binding. Message handles are scoped to the current connection.

History reads cannot activate old chat as prompts and do not advance native Mail cursors. The integration offers [explicit deferred Mail](cccc-mail.md) when the provider advertises its complete bounded-read and durable-receipt contract. Content-free native Mail notices use ordinary admission and never consume a batch or import email reminder rules.

## Inspect Signed Message Traces

Use an authorized caller with `plugin.cccc.messages.trace.read` on the selected instance binding. Inspect the current message handle with the CLI or the signed manager path.

```bash
houmao-cccc --gateway-url "$TARGET_GATEWAY_URL" --signer-binding "$SIGNER_BINDING" \
    chat trace --handle "$HANDLE"

houmao-mgr --print-json agents single --agent-id "$TARGET_AGENT_ID" access request \
    --url "$TARGET_GATEWAY_URL" --context-id "$TARGET_CONTEXT_ID" \
    --generation "$TARGET_GENERATION" --presence "$TARGET_GATEWAY_PRESENCE" \
    GET "/v1/plugins/$INSTANCE/messages/$HANDLE/trace"
```

Use the returned `next_cursor` to continue inspection with `--cursor` on the CLI or `cursor` in the HTTP query. A verified record contains the operation, native event, reply parent when applicable, registration, admitted caller, and content or outcome digests. The detached SSHSIG covers the `metadata` object serialized as compact ASCII JSON with sorted keys. Use the returned public key and signature namespace to verify it. Evidence can also be pending, fail verification, or be unavailable for a historical event.

The gateway stores trace evidence in the owner-private state for the selected binding. It rotates the Ed25519 attestation key after 90 days of use and keeps retired public keys for verification. Trace records expire after 180 days by default. Set `trace_retention_days` in the plugin configuration to change that window. Recover a known committed outcome using its retained correlation. Ordinary chat returns message and delivery fields only. [Gateway Authorization Policy](operations/authorization-policy.md)

## Qualification and Cleanup

[Agent instructions](../../../examples/cccc-gateway/agent-instructions.md) explain the local commands and reply contract. Actual-provider integration, installed-wheel checks, deterministic failure tests, and the two-real-agent smoke are distinct acceptance gates. Missing service, model, or fixture prerequisites are failures of setup, not passing tests. Qualification artifacts retain only sanitized versions, identifiers, hashes, and outcomes; private credentials and native agent output stay outside the checkout.

Disconnect or detach the gateway to release the current receiver cleanly. Revoke only grants created for the test and stop only captured owned agent/service identities. CCCC owns retained ledger history. No plugin payload spool needs draining.
