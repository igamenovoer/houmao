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

# Remove Agent Instance

Use this action when the operator wants to delete a managed agent's session envelope (and Hermes named-profile ownership) and retire or purge its registry record while preserving managed memory (`houmao-memo.md` and `pages/`). For log or mailbox-secret maintenance only, route to `houmao-shared-routines->houmao-agent-instance->cleanup()`.

## Workflow

1. **Resolve the explicit target**: require `--agent-id <agent-id>` or `--agent-name <agent-name>` on `agents single` (`agents self` omits `remove`).
2. **Confirm force and purge flags explicitly**:
   - Default `remove` requires a non-live (`stopped`) target, deletes the session root, and transitions the registry record to `retired` (`relaunchable = false`).
   - Add `--force` only when explicitly authorized to stop a healthy, degraded, or stale `active` session before deleting its session artifacts.
   - Add `--purge` only when explicitly authorized to delete the registry record completely instead of leaving it `retired`.
   - Add `--dry-run` when the operator asks to preview planned deletions without mutating disk or registry state.
3. **Execute `agents single ... remove`** using the parent's resolved launcher.
4. **Report exact outcomes**: report `planned_actions`, `applied_actions`, `blocked_actions`, and `preserved_actions`, noting that managed memory remains preserved.

If the request does not map cleanly to these steps, use the native planning tool to build a step-by-step plan from [../SKILL-MAIN.md](../SKILL-MAIN.md) and the user request, then execute the plan.

## Command Shapes

```bash
<chosen houmao-mgr launcher> agents single --agent-id <agent-id> remove [--dry-run] [--force] [--purge]
<chosen houmao-mgr launcher> agents single --agent-name <agent-name> remove [--dry-run] [--force] [--purge]
```

## Guardrails

- DO NOT call retired `agents single ... cleanup session` or `--purge-registry`.
- DO NOT add `--force` against a live or broken `active` agent unless the operator explicitly authorized stopping and removing it.
- DO NOT add `--purge` unless the operator explicitly asked to delete the registry record completely.
- DO NOT route instance removal to `agents self` or `admin cleanup runtime`.
- DO NOT claim `remove` deletes managed memory; memory roots remain preserved.
