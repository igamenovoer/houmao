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

# Start Stopped Agent Instance

Use this action only to start an existing `stopped` managed agent (`stopped -> active`, whether created via `project agents create`, stopped via `agents single ... stop`, or rebuilt via `project agents rebuild`) on its preserved home, `agent_id`, session root, and persisted gateway configuration.

## Workflow

1. **Confirm `start` is the right lifecycle verb**: `start` handles only `stopped -> active`. For an `active`, degraded, or stale agent, route to `houmao-shared-routines->houmao-agent-instance->restart()`; for a fresh agent birth, route to `houmao-shared-routines->houmao-agent-instance->launch()`.
2. **Resolve the explicit target**: require `--agent-id <agent-id>` or `--agent-name <agent-name>` on `agents single` (`agents self` omits `start`).
3. **Apply `--chat-session-mode` conservatively**: omit chat-session flags by default. On the initial `start` of a never-started `create`d agent (`has_started = false`), Houmao starts a fresh chat (`new`) rather than firing a stored launch-profile restart chat policy unless `--chat-session-mode` is passed explicitly. On subsequent `stop` + `start` cycles (`has_started = true`), omitting `--chat-session-mode` honors the stored profile policy (or `new`). Pass `--chat-session-mode [new|tool_last_or_new|exact]` (plus `--chat-session-id <id>` for `exact`) only when explicitly requested.
4. **Execute `agents single ... start`** using the parent's resolved launcher.
5. **Verify live activation**: confirm the record transitioned to `active`, the persisted gateway configuration attached (for managed mode), and `native_surface` is live. For native headless agents, note that `start` records the chat-session selector for the next managed prompt rather than sending a prompt itself.

If the request does not map cleanly to these steps, use the native planning tool to build a step-by-step plan from [../SKILL-MAIN.md](../SKILL-MAIN.md) and the user request, then execute the plan.

## Command Shapes

```bash
<chosen houmao-mgr launcher> agents single --agent-id <agent-id> start [--port <pair-port>] [--chat-session-mode new|tool_last_or_new|exact] [--chat-session-id <id>]
<chosen houmao-mgr launcher> agents single --agent-name <agent-name> start [--port <pair-port>] [--chat-session-mode new|tool_last_or_new|exact] [--chat-session-id <id>]
```

## Guardrails

- DO NOT run `start` on a healthy `active` agent (use `restart`) or a `retired` agent.
- DO NOT call retired `agents single ... relaunch` or `project agents launch --reuse-home`.
- DO NOT silently fall back to `project agents launch` when `start` fails for missing authority.
- DO NOT add `--chat-session-mode tool_last_or_new` or `exact` unless the caller explicitly asked to continue a provider conversation.
