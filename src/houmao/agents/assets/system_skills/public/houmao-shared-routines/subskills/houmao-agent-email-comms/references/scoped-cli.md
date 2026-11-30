# Scoped Mail Commands

Resolve the current managed session once and select the offline or online binding for this work.

```bash
houmao-mgr agents self email resolve-live
houmao-mgr agents self email status
houmao-mgr agents self email list --channel "$MAIL_CHANNEL" --expected-binding-id "$BINDING_ID" --box inbox
houmao-mgr agents self email mark --channel "$MAIL_CHANNEL" --expected-binding-id "$BINDING_ID" --message-ref "$MESSAGE_REF" --read
```

With an attached gateway, the command verifies and signs the challenge using the current managed generation. End the operation on proof refusal, unavailable policy, or a binding conflict. An explicitly bare agent uses the shared adapter. A dead managed gateway requires recovery.

Use the first write receipt to report a send, reply, or post. The verified `message_ref` is a top-level field. For detail lookup, use `email peek` with the receipt's channel and binding. Select the writing agent for send and reply or the addressed recipient for post. The action pages show read-only reconciliation for a submission-only result or an uncertain write. [Send](../commands/send.md) · [Reply](../commands/reply.md) · [Post](../commands/post.md)
