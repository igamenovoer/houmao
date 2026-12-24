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

# Use Gateway-Only Control and Plugin Services (`gateway-services`)

## Workflow

1. **Confirm gateway-specific scope**: use `houmao-shared-routines->houmao-agent-inspect` for generic read-only inspection and `houmao-shared-routines->houmao-agent-messaging` for transport-neutral `request`/`prompt`/`interrupt`; use `gateway-services` when operating gateway-only `/v1/control/*` surfaces or attached gateway plugins such as `houmao-cccc`.
2. **Verify live gateway attachment** via `agents single ... gateway status` or `agents self gateway status` when not already confirmed, recovering any missing target, prompt/key sequence, or plugin `--instance` before running commands.
3. **Execute the matching CLI or HTTP surface**:
   - Use `control prompt` or `control interrupt` for native control. Use `gateway send-keys` and `gateway tui {state|history|watch|note-prompt}` for specialized terminal operations.
   - **Mode-specific control HTTP** (see [../references/http-surface.md](../references/http-surface.md)): `headless` (`/v1/control/headless/{state,next-prompt-session}`), `service` (`/v1/control/service/{state,requests/{request_id}}`), `web` (`/v1/control/web/{state,history}`), and `tui` (`/v1/control/tui/{state,history,note-prompt}`).
   - With a configured CCCC gateway instance, use `houmao-mgr agents self chat` for ordinary conversation and `agents self cccc-mail` for deferred correspondence (bundled in the core `Houmao` package alongside `houmao-cccc` and `houmao-cccc-gateway`). Choose a Group with `--instance NAME` on either group.
4. **Route signed custom JSON calls or mounts** to `houmao-shared-routines->houmao-agent-access->request()` and `houmao-shared-routines->houmao-agent-files`, and `/v1/email/*` to `houmao-shared-routines->houmao-agent-email-comms`.

If the request does not map cleanly to these steps, use the native planning tool to build a step-by-step plan from [../references/http-surface.md](../references/http-surface.md) and the user request, then execute the plan.

## Representative Commands

```bash
# Gateway-only control and TUI tracking
<chosen houmao-mgr launcher> agents single --agent-id <id> control prompt --text "<text>" [--admission-policy ready-only|if-no-pending|always]
<chosen houmao-mgr launcher> agents single --agent-id <id> gateway send-keys --sequence "<keys>"
<chosen houmao-mgr launcher> agents self gateway tui state

# houmao-cccc plugin via verified managed self or explicit gateway
houmao-mgr agents self capabilities
houmao-mgr agents self chat members
houmao-mgr agents self chat send --to "$ACTOR_ID" --text 'Ready for review.'
houmao-mgr agents self chat inbox
houmao-mgr agents self chat get-body "$HANDLE"
houmao-mgr agents self chat mark-read "$HANDLE"
houmao-mgr agents self chat reply "$HANDLE" --text 'Approved.'
houmao-mgr agents self chat progress "$HANDLE"
```

A CCCC chat notice gives an unread count and the corresponding commands for its instance. Choose a handle from an inbox preview. A full read preserves exact UTF-8 bytes. Use `chat mark-read HANDLE` for a silent acknowledgment and `chat progress HANDLE --recipient ACTOR` to inspect processing evidence. For an uncertain write run `houmao-mgr agents self operations reconcile OPERATION_ID`.

## Guardrails

- Use the typed control operation for native input and the work request operation for attributed tasks.
- DO NOT guess `{gateway.base_url}` or send unsigned HTTP to routes requiring verified caller proof, or conflate `houmao-cccc` plugin chat/mail with native Houmao `/v1/email/*`.
