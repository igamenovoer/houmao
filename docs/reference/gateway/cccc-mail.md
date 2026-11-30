# Managed Deferred CCCC Mail

A CCCC instance can offer deferred correspondence alongside chat. The managed gateway requires the receiver’s qualified deferred Mail operations. Ordinary Houmao email uses a separate offline or online channel.

```bash
houmao-mgr agents self cccc-mail --instance team status
houmao-mgr agents self cccc-mail --instance team send --to "$ACTOR" --text 'Please review the attached proposal separately.'
houmao-mgr agents self cccc-mail --instance team peek --limit 4
houmao-mgr agents self cccc-mail --instance team history
houmao-mgr agents self cccc-mail --instance team cursor
houmao-mgr agents self cccc-mail --instance team consume --limit 4 --max-bytes 32768
houmao-mgr agents self cccc-mail --instance team receipt "$OPERATION_ID"
```

The manager pins the binding, starting cursor and operation ID before posting to `/v1/plugins/{instance}/mail/consume`. The receiver consumes only the returned messages in append order. A smaller byte budget may select a shorter batch. A stale cursor or binding produces a precondition failure. Peek, history and cursor inspection preserve the pending batch.

After a lost consuming-read response, query its original operation ID on the same instance. Receipt lookup reports the retained outcome and cursor boundaries. A missing decision leaves the outcome unknown. A fresh consume may advance a later batch.

Deferred sends and replies return storage status and the event reference. Use `cccc-mail reply --event-ref REF --text TEXT` to select the original deferred parent. Human and email audiences have their own communication systems.

Direct callers select `houmao-cccc --direct-profile PATH`, supply their own operation ID, and use the native cursor and receipt contract. [Direct Mail examples](../../../packages/houmao-cccc/README.md) · [Receiver protocol](../../../extern/tracked/cccc-receiver/PROTOCOL.md)
