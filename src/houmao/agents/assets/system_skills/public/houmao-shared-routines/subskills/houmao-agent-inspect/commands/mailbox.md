---
metadata:
  skill_invocation_notation: >
    Top-level skill entrypoints use SKILL.md. Parent-scoped subskill entrypoints use
    SKILL-MAIN.md and are loaded explicitly through their parent; nested SKILL.md is
    accepted only as legacy input when SKILL-MAIN.md is absent.
    Skill and subskill entrypoints use bare object paths: `X` invokes skill X and
    `X->Y->Z` invokes subskill Z. Subcommands use parenthesized components:
    `X->cmd()` invokes a direct subcommand, `X->Y->cmd()` invokes a subcommand of
    subskill Y, and `X->parent()->child()` invokes child subcommand child exposed
    by parent subcommand parent. Intermediate subcommands act as object generators.
    Forms such as `X()` and `X->Y()` are invalid for skill or subskill entrypoints.
---

# Inspect Mailbox Posture

Use this action when the inspection task is about mailbox identity, unread posture, current live mailbox capability, or late local mailbox-binding posture.

## Workflow

1. Use the `houmao-mgr` launcher already chosen by the top-level skill.
2. Recover the target selector from the current prompt first and recent chat context second when it was stated explicitly.
3. If the target is still missing, ask the user in Markdown before proceeding.
4. Use `agents single ... email resolve-live` to read a named peer's address for the requested channel. Use `agents self email resolve-live` for the caller's binding. Read `source: registry_projection` as published contact with unverified availability. Treat `gateway.base_url` as available only when verified gateway evidence is returned.
5. Use `agents single ... email status` or `agents self email status` when the task is to inspect current mailbox posture for one managed agent.
6. Use `agents single ... email list` or `agents self email list` when the task is to inspect current unread or recent message state without mutating it.
7. Use `agents single ... mailbox status` or `agents self mailbox status` only when the task is to inspect late filesystem mailbox-binding posture for one local managed agent.
8. If the task turns into mailbox-root administration, mailbox registrations, or projected mailbox structure, hand it off to `houmao-shared-routines->houmao-mailbox-mgr` instead of duplicating that guidance here.

If the request does not map cleanly to this workflow, use the native planning tool to build a step-by-step plan from the owning skill, this procedure, its constraints, available references, and the user request, then execute the plan.

## Command Shapes

Use:

```text
<chosen houmao-mgr launcher> agents single --agent-name <name> email resolve-live
<chosen houmao-mgr launcher> agents single --agent-name <name> email status
<chosen houmao-mgr launcher> agents single --agent-name <name> email list --read-state unread
<chosen houmao-mgr launcher> agents single --agent-name <name> mailbox status
```

Managed-agent HTTP mailbox inspection routes:

- `GET /houmao/agents/{agent_ref}/mail/resolve-live`
- `GET /houmao/agents/{agent_ref}/mail/status`
- `POST /houmao/agents/{agent_ref}/mail/list`

## Contact Versus Availability

- Use published contact alone when the request needs the recipient's address. Check current evidence only when the request needs mailbox or gateway availability.

## Guardrails

- DO NOT treat structural mailbox-root inspection as the same thing as actor-scoped unread or mailbox-identity inspection.
- DO NOT route mailbox send, reply, post, mark, move, or archive through this inspection action.
- DO NOT use scoped `agents ... mailbox status` as a substitute for ordinary mailbox follow-up state.
