# Houmao CCCC Plugin

`houmao-cccc` is an optional distribution for owner-bound CCCC chat and deferred Mail. Install it with Houmao in the gateway or direct CLI environment.

```bash
pixi run python -m build --wheel packages/houmao-cccc
# In the selected Houmao environment:
python -m pip install packages/houmao-cccc/dist/houmao_cccc-0.3.0-py3-none-any.whl
```

The distribution requires Houmao `>=3.1.0,<4` and CCCC external receiver protocol `2`. Managed chat requires the provider's `chat_inbox_notices_v1` capability. The CLI discovers the agent's verified gateway and obtains the connection token for `chat send` from that instance's `members` operation. An enrolled caller can pass the exact `--gateway-url`, `--instance`, and `--signer-binding`.

The selected gateway instance or direct Actor profile determines the CCCC Group. Use `members --group GROUP_ID` to assert that selection. A mismatch returns `group_conflict`. Run `houmao-cccc --version` to see the installed version and `houmao-cccc --help` for examples in both modes.

Build the pinned CCCC source with the tracked receiver patches. Each plugin instance selects one provisioned Group, Actor, and Actor generation for one Houmao owner. Scheduled polling and push control automatic notice timing. CCCC retains unread chat and delivery outcomes for the selected registration. [Integration reference](../../docs/reference/gateway/cccc.md) · [Native example](../../examples/cccc-gateway/README.md)

## Read, Acknowledge, and Reply

The gateway sends an unread count and a short command guide when it can admit an ordinary turn. Open the inbox during any active turn to see addressed messages before a notice arrives. For a nondefault instance, use `houmao-cccc --instance team chat inbox`. Each handle identifies its issuing instance.

```bash
houmao-cccc chat inbox
houmao-cccc chat details --handle "$HANDLE"
houmao-cccc chat ack --handle "$HANDLE"
houmao-cccc chat reply --handle "$HANDLE" --operation-id "$REPLY_ID" --text 'Reviewed.'
```

Take `HANDLE` from the selected inbox header. A detail response with `complete: false` includes a cursor to pass as `--cursor` on the next detail call. Use `chat ack` to mark that one message as read. Reading or replying preserves its unread state. If an ACK response is lost, repeat it using the same handle. Use `chat history --event-id` to find a fresh handle if the gateway issues a stale-handle error. Use a fresh operation ID for a new reply and reuse it to retry the same reply.

## Direct Chat and Discovery

Use `--direct-profile` to select the same private Actor profile format used by the gateway. The profile contains schema version `1`, the Houmao `agent_id`, CCCC `endpoint`, `group_id`, `actor_id`, `actor_generation`, and an Actor grant `token`. Keep the file owner-only and outside the checkout. The CLI checks the current managed agent's identity when available. An unmanaged caller supplies the expected owner using `--agent-id`.

```bash
houmao-cccc --direct-profile "$CCCC_PROFILE" discovery
houmao-cccc --direct-profile "$CCCC_PROFILE" members --group "$GROUP_ID"
houmao-cccc --direct-profile "$CCCC_PROFILE" chat deliveries --event-id "$EVENT_ID"
houmao-cccc --direct-profile "$CCCC_PROFILE" chat pull --limit 16
houmao-cccc --direct-profile "$CCCC_PROFILE" chat ack --handle "$HANDLE"
houmao-cccc --direct-profile "$CCCC_PROFILE" chat reply \
  --handle "$HANDLE" --operation-id reply-1 --text 'I can take this.'
```

`chat pull` returns an ordered list of messages. Each entry includes its sender, original timestamp, mode, text, native event ID, and short handle. Use the handle in a later invocation to acknowledge just that message or to reply. Direct chat keeps each claim private beside the selected profile for up to one day. The provider can expire its underlying claim sooner. The `selection` field reports when a pull reaches a bound, obtains no further offer, or returns a prefix after an interruption. When the gateway already holds the receiver lease, direct pull reports a lease conflict.

`discovery` gives the CCCC endpoint, Actor registration, and advertised operations in either mode. Use those descriptors with an explicitly provisioned Actor credential in the native CCCC client for advanced operations. [Actor RPC](../../extern/tracked/cccc-receiver/PROTOCOL.md#actor-rpc)

## Direct Mail

Use the same explicit profile for CCCC Mail. Read the current native `cursor.event_id` with `mail cursor` and supply it as `--expected-cursor`. The initial cursor is an empty string. `mail peek` inspects without consuming. `mail reply --event-id` selects a native Mail parent from an Actor-visible result.

```bash
houmao-cccc --direct-profile "$CCCC_PROFILE" mail cursor
houmao-cccc --direct-profile "$CCCC_PROFILE" mail read \
  --operation-id read-1 --expected-cursor "$CURSOR_EVENT_ID"
houmao-cccc --direct-profile "$CCCC_PROFILE" mail reads --operation-id read-1
```

If a read outcome is uncertain, use the same operation ID to look up its authoritative receipt. CCCC Mail has its own cursor and receipts, independent of Houmao's offline and online email slots. [Mail contract](../../docs/reference/gateway/cccc-mail.md)
