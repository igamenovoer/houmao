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

# Restart Active or Broken Agent Instance

Use this action to restart or recover an `active` managed agent (healthy, `degraded_missing_primary`, or `stale_missing_session`) in place on its recorded identity, session root, built home, birth `--tmux-server` socket, and run mode without rebuilding the home.

## Workflow

1. **Distinguish `restart` from `start`, `refresh`, and `rebuild`**: use `native-resources` (`refresh --check` or `refresh`) when reloading native skills/MCP without restarting; use `start` for a `stopped` agent (`stopped -> active`); use `stop` + `project agents rebuild` + `start` when birth inputs changed; use `restart` for healthy `active` refresh, dead-gateway recovery on a verified live body, degraded primary rebuild, or stale manifest revival.
2. **Resolve target scope**: use `agents self restart` only when clearly requested from inside the verified current managed session (active current-session refresh only); otherwise require explicit `--agent-id` or `--agent-name` on `agents single`.
3. **Apply `--chat-session-mode` and `--full` conservatively**: omit chat-session flags to honor the stored profile restart policy (or `new` default); pass `--chat-session-mode [new|tool_last_or_new|exact]` (plus `--chat-session-id <id>` for `exact`) only when explicitly requested. Pass `--full` only when a fresh provider body, runtime generation, and managed-self signing key are required rather than gateway-only recovery on a verified live body.
4. **Execute `restart`** using the parent's resolved launcher.
5. **Verify recovery** with the scoped state command (`agents single|self state`). If stale authority has an unreadable manifest, report the blocker and direct the operator to `agents single ... remove --force --purge` followed by a fresh `project agents launch`.

If the request does not map cleanly to these steps, use the native planning tool to build a step-by-step plan from [../SKILL-MAIN.md](../SKILL-MAIN.md) and the user request, then execute the plan.

## Command Shapes

```bash
<chosen houmao-mgr launcher> agents self restart [--full] [--chat-session-mode new|tool_last_or_new|exact] [--chat-session-id <id>]
<chosen houmao-mgr launcher> agents single --agent-id <agent-id> restart [--full] [--port <pair-port>] [--chat-session-mode ...] [--chat-session-id <id>]
<chosen houmao-mgr launcher> agents single --agent-name <agent-name> restart [--full] [--port <pair-port>] [--chat-session-mode ...] [--chat-session-id <id>]
```

For native headless agents, `restart` records the chat-session selector for the next managed prompt rather than sending a prompt itself.

## Guardrails

- DO NOT run `restart` on a `stopped` agent (use `houmao-shared-routines->houmao-agent-instance->start()`).
- DO NOT call retired `agents single ... relaunch` or `agents self relaunch`.
- DO NOT guess the target agent, silently substitute `project agents launch` when `restart` fails, or claim `restart` rebuilds home files or switches `--tmux-server` or run mode.
- DO NOT add `--chat-session-mode tool_last_or_new` or `exact` unless the caller explicitly asked to continue conversation state.
