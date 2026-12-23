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

# Rebuild Stopped Agent Home

Use this action when the operator wants to re-apply updated launch-profile or specialist birth inputs onto an existing `stopped` managed agent's preserved home while keeping its `agent_id`, provider-local chat history, memory, `session_root`, `queue.sqlite`, and gateway access continuity.

## Workflow

1. **Confirm target identity and `stopped` state**: require `--agent-id <agent-id>` and the updated source (`--profile <profile>` or `--specialist <specialist>`). Verify the target is `stopped` before mutating; if the agent is `active`, stop it explicitly with `houmao-shared-routines->houmao-agent-instance->stop()` first (only when authorized).
2. **Check compatibility constraints**: `rebuild` requires the same runtime root and tool family, preserves `gateway_mode` (`managed` vs `bare`; changing `gateway_mode` is rejected), and rejects `--env-set`, `active` targets, and `retired` targets.
3. **Select only explicitly requested birth or gateway overrides**: explicitly supplied gateway overrides (including `--gateway-port`, `--plugins-config`, `--plugin-config-override`, `--gateway-access-config`, `--gateway-admin-seed`, and tri-state `--gateway-background / --no-gateway-background`) merge into `gateway/desired-config.json` while unspecified saved settings remain intact (`--no-gateway` only confirms bare mode and rejects `managed <-> bare` changes). Passing `--executor` routes the rebuild through the bound execution owner.
4. **Execute `houmao-mgr project agents rebuild`** using the parent's resolved launcher.
5. **Report the rebuilt `stopped` state**: confirm `agent_id`, `home_path`, `manifest_path`, `lifecycle_state = "stopped"`, `stop_reason = "rebuilt"`, and the next step `houmao-mgr agents single --agent-id <agent-id> start`.

If the request does not map cleanly to these steps, use the native planning tool to build a step-by-step plan from **Command Shapes** and the user request, then execute the plan.

## Command Shapes

```bash
<chosen houmao-mgr launcher> project agents rebuild --agent-id <agent-id> --profile <profile> [options]
<chosen houmao-mgr launcher> project agents rebuild --agent-id <agent-id> --specialist <specialist> [options]
```

## Guardrails

- DO NOT run `project agents rebuild` against an `active` or `retired` agent; stop an active agent explicitly first, or use `remove --force --purge` plus `project agents launch` for a clean replacement.
- DO NOT pass `--env-set` to `project agents rebuild`.
- DO NOT use `project agents rebuild` to switch tools or change `gateway_mode` (`managed` <-> `bare`); remove and re-create or re-launch instead.
- DO NOT use retired `project agents launch --reuse-home` or `project agents launch --force`; rebuild the stopped home and then start it with `houmao-shared-routines->houmao-agent-instance->start()`.
