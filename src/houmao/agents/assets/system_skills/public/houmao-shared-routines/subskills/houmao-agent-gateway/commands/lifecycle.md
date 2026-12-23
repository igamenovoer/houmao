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

# Inspect and Recover a Gateway

Start with `houmao-mgr agents self state` and `houmao-mgr agents self capabilities`. The manifest records the permanent gateway mode. Managed launch starts the gateway and waits for startup. Use `--no-gateway` at launch for one-off bare execution.

```bash
houmao-mgr agents single --agent-id "$AGENT_ID" gateway status
houmao-mgr agents single --agent-id "$AGENT_ID" restart
```

A dead managed gateway leaves the agent's recorded state available. Ordinary control, email, memory, files, and services must wait for recovery. `restart` verifies the native body and original CCCC registration before recovering the original signing generation. Use `restart --full` for a fresh generation. Live attach and detach return corrective help.

Supply `--plugins-config`, `--gateway-access-config`, and `--gateway-admin-seed` on `project agents create`, `project agents launch`, or `project agents rebuild` as required by the deployment.
