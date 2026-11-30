# List Structural Mailbox Messages

Use this action only when the user wants structural message projections for one registered mailbox address.

## Workflow

1. Determine whether the task targets one arbitrary filesystem mailbox root or the active project mailbox root.
2. Require the mailbox address whose structural message projections should be listed.
3. Use the `houmao-mgr` launcher already chosen by the top-level skill.
4. Run the matching mailbox messages list command.
5. Report the structural message payload and keep the structural-only boundary explicit.

If the request does not map cleanly to this workflow, use the native planning tool to build a step-by-step plan from the owning skill, this procedure, its constraints, available references, and the user request, then execute the plan.

## Command Shape

```bash
<chosen houmao-mgr launcher> mailbox messages list --address <address> [--mailbox-root <root>]
<chosen houmao-mgr launcher> project mailbox messages list --address <address>
```

## Guardrails

- DO NOT treat this action as unread-state inspection.
- DO NOT mark messages read, archived, or deleted from this action.
- DO NOT switch to `houmao-mgr agents self email ...` or `houmao-mgr agents single ... email ...` unless the user actually needs actor-scoped mailbox participation state.
