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

# Clean Up Agent Instance Maintenance Artifacts

Use this action only when the user wants to clean session-local `logs` or `mailbox` maintenance artifacts for one managed session. For deleting a session envelope or retiring/purging a registry record, route to `houmao-shared-routines->houmao-agent-instance->remove()`.

## Workflow

1. Use the `houmao-mgr` launcher already chosen by the top-level skill.
2. Determine which maintenance cleanup kind the user wants:
   - `logs` for session-local runtime log artifacts
   - `mailbox` for session-local mailbox secret material
3. Recover one supported selector from the current prompt first and recent chat context second when it was stated explicitly:
   - Prefer `--manifest-path` or `--session-root` from recent stop output when present.
   - Use `--agent-id` or `--agent-name` when no durable path locator is available but the target identity was stated explicitly.
4. If the cleanup kind or selector is still missing, ask the user in Markdown before proceeding. Prefer a compact table that shows the cleanup kind choices (`logs` vs `mailbox`) and the selectors still needed.
5. Include `--dry-run` only when the user explicitly asks to preview cleanup.
6. Run `agents single ... cleanup logs` or `agents single ... cleanup mailbox`.
7. Report the resulting `planned_actions`, `applied_actions`, `blocked_actions`, and `preserved_actions`.

If the request does not map cleanly to this workflow, use the native planning tool to build a step-by-step plan from the owning skill, this procedure, its constraints, available references, and the user request, then execute the plan.

## Command Shape

Run one of the direct maintenance cleanup commands:

```bash
<chosen houmao-mgr launcher> agents single --agent-id <agent-id> cleanup logs [--manifest-path <path> | --session-root <path>] [--dry-run]
<chosen houmao-mgr launcher> agents single --agent-name <agent-name> cleanup mailbox [--manifest-path <path> | --session-root <path>] [--dry-run]
```

## Guardrails

- DO NOT call retired `agents single ... cleanup session` or `--purge-registry`; use `houmao-shared-routines->houmao-agent-instance->remove()` (`agents single ... remove [--dry-run] [--force] [--purge]`) for session deletion and registry retirement or purge.
- DO NOT route cleanup work to `agents self`; destructive cleanup belongs under `agents single ... cleanup`.
- DO NOT route instance cleanup to `admin cleanup runtime ...`; that broader maintenance surface is out of scope.
- DO NOT guess the cleanup kind or cleanup selector.
- DO NOT widen a vague cleanup request into `logs` or `mailbox` cleanup without user confirmation.
- DO NOT assume cleanup is safe for a live session; stop the session or confirm non-live state first.
