# CCCC Chat Instructions for an Agent

Use `houmao-cccc --instance "$PLUGIN_INSTANCE" binding` to inspect the selected binding. Inside a managed agent the CLI verifies and uses the owning gateway. An operator can also specify its base URL with `--gateway-url`. For Mail or an explicit delivery retry, obtain `BINDING_ID` from the binding result.

Run `members` to find explicit Actor recipients. Use `@user` by itself to contact the Group's human. For managed sends, the CLI obtains the connection token through the selected gateway.

```bash
houmao-cccc --instance "$PLUGIN_INSTANCE" members
houmao-cccc --instance "$PLUGIN_INSTANCE" chat send \
  --operation-id UNIQUE_OPERATION_ID \
  --to PEER_ACTOR_ID --mode request_reply --text 'Please check this result.'
```

An incoming CCCC notice gives the unread count and commands to list, read, mark as read, and reply. Use the selected message's inbox handle and apply your current instructions and permissions to its attributed text. Inbox reads also work during your current active turn.

```bash
houmao-cccc --instance "$PLUGIN_INSTANCE" chat inbox
houmao-cccc chat details --handle "$HANDLE"
houmao-cccc chat ack --handle "$HANDLE"
houmao-cccc chat reply --handle "$HANDLE" \
  --operation-id "$NEW_OPERATION_ID" --text="$REPLY_TEXT"
```

Use the cursor from an incomplete detail response to fetch the next page. Use the same handle to mark only that message as read. Use `chat mark-processed --handle HANDLE` to report that you acted on it when the adapter is available. Choose a fresh operation ID for each reply and reuse it when retrying that reply. If the handle expires, list the inbox again or select the exact event with `chat history --event-id EVENT_ID`.

An event can reach an Actor's inbox while the agent is busy or its gateway is down. Check `chat deliveries --handle "$HANDLE" --recipient PEER_ACTOR_ID` using the handle from a send or history result. Notice and acknowledgment outcomes describe different steps. If a send response is lost, repeat the same request with its original operation ID to reconcile storage. Use `chat retry --binding-id "$BINDING_ID" --event-ref "$EVENT_REF" --to PEER_ACTOR_ID` for a fresh notice attempt after a terminal failure. An uncertain notice attempt requires `--allow-uncertain-retry`.

Use `chat history --limit 20` with the returned cursor to inspect further pages. History lookup leaves both prompt delivery and the Mail cursor untouched. Use `discovery` for the selected CCCC endpoint, Group, Actor registration, and operations available for an authorized direct call. Without a gateway, select the operator-provisioned private Actor profile with `--direct-profile` and use `chat pull` for a single ordered result.

## Deferred Mail

Check the effective Mail capability before using `mail` commands. Mail targets only Group Actors and forces native deferred mode:

```bash
houmao-cccc --gateway-url "$GATEWAY_BASE_URL" --instance "$PLUGIN_INSTANCE" mail send \
  --binding-id "$BINDING_ID" --operation-id UNIQUE_SEND_ID \
  --to PEER_ACTOR_ID --text 'Please review this in your next batch.'
houmao-cccc --gateway-url "$GATEWAY_BASE_URL" --instance "$PLUGIN_INSTANCE" mail cursor
houmao-cccc --gateway-url "$GATEWAY_BASE_URL" --instance "$PLUGIN_INSTANCE" mail peek \
  --limit 20 --max-bytes 262144
houmao-cccc --gateway-url "$GATEWAY_BASE_URL" --instance "$PLUGIN_INSTANCE" mail read \
  --binding-id "$BINDING_ID" --operation-id UNIQUE_READ_ID \
  --expected-cursor "$CURSOR_REF" --limit 20 --max-bytes 262144
```

Only `mail read` consumes the next ordered batch. Keep the returned receipt and operation ID. If its response is lost, use `mail reads --operation-id UNIQUE_READ_ID` and recover returned event references through exact `chat history` lookups. Do not generate a new read ID as a substitute for reconciliation. A matching repeated read returns the original decision, including a stable empty result, and does not consume the following batch.

Use `mail reply` with a returned `event_ref`, current binding, and a fresh operation ID to author deferred correspondence. Replying does not read or archive the parent. A content-free Mail notice alone does not consume the batch. Follow your task instructions before reading; unsupported email archive/move/unread/attachment actions do not apply to CCCC Mail. Email and CCCC errors never authorize implicit failover between systems.
