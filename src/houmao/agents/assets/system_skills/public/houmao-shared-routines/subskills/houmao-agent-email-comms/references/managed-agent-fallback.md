# Managed Email and Bare Sessions

Use `houmao-mgr agents self email status` to inspect the selected agent's mailbox slots. Managed sessions execute ordinary email through the owning gateway. Bare sessions use the caller's OS permissions for one-off shared-adapter access.

## Supported Commands

```bash
<chosen houmao-mgr launcher> agents self email status
<chosen houmao-mgr launcher> agents self email list --channel <channel> --expected-binding-id <binding_id>
<chosen houmao-mgr launcher> agents self email peek --channel <channel> --expected-binding-id <binding_id> --message-ref <message_ref>
<chosen houmao-mgr launcher> agents self email read --channel <channel> --expected-binding-id <binding_id> --message-ref <message_ref>
<chosen houmao-mgr launcher> agents self email send --channel <channel> --expected-binding-id <binding_id> --to <recipient> --subject <subject> --body-content <body>
<chosen houmao-mgr launcher> agents self email reply --channel <channel> --expected-binding-id <binding_id> --message-ref <message_ref> --body-content <body>
<chosen houmao-mgr launcher> agents self email mark --channel <channel> --expected-binding-id <binding_id> --message-ref <message_ref> --read
<chosen houmao-mgr launcher> agents self email move --channel <channel> --expected-binding-id <binding_id> --message-ref <message_ref> --destination-box <box>
<chosen houmao-mgr launcher> agents self email archive --channel <channel> --expected-binding-id <binding_id> --message-ref <message_ref>
<chosen houmao-mgr launcher> agents single --agent-id <agent-id> email status
<chosen houmao-mgr launcher> agents single --agent-id <agent-id> email list --channel <channel> --expected-binding-id <binding_id>
<chosen houmao-mgr launcher> agents single --agent-id <agent-id> email send --channel <channel> --expected-binding-id <binding_id> --to <recipient> --subject <subject> --body-content <body>
<chosen houmao-mgr launcher> agents single --agent-id <agent-id> email post --channel offline --expected-binding-id <binding_id> --subject <subject> --body-content <body>
<chosen houmao-mgr launcher> agents single --agent-id <agent-id> email peek --channel offline --expected-binding-id <binding_id> --message-ref <post_ref>
```

Use only the structured fields returned by `agents self email resolve-live` or `agents single ... email resolve-live` for mailbox identity, transport, and fallback inputs.

`post` is filesystem-only in v1 and refuses live TUI submission fallback.

A dead managed gateway refuses email. Inspect persisted evidence or recover the agent with `agents single ... restart`.

Use placement commands only when the selected binding supports them. The manager route uses the same protected placement restrictions as the gateway.
