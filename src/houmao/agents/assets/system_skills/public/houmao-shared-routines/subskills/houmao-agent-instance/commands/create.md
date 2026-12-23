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

# Create Agent Instance Home

Use this action when the operator wants to materialize a managed-agent home, memory seed, optional Agent Definition workspace, session manifest (`has_started = false`, `native_surface = null`), and non-live gateway `desired-config.json` without starting tmux, a provider process, or a gateway listener.

## Workflow

1. **Confirm the project-scoped source**: require `--profile <profile>` or `--specialist <specialist> --name <agent-name>` (mutually exclusive). Ask with `Required` / `Optional` labels if source or required identity is missing.
2. **Reject one-off live environment overrides**: `--env-set` applies only to live launches and is rejected by `create`. Persist reusable environment defaults on the project profile instead.
3. **Select only explicitly requested birth, gateway, mailbox, mode, tmux, and `--executor` options** from **Command Shapes and Options** below (omitting `--mode` or `--tmux-server` when stored profile or tool defaults should govern; see [Qualified Run Modes](../../houmao-agent-definition/references/common/profile-lanes.md#qualified-run-modes)).
4. **Execute `houmao-mgr project agents create`** using the parent's resolved launcher.
5. **Report the prepared `stopped` record**: report `agent_id`, `home_path`, `manifest_path`, `lifecycle_state = "stopped"`, `stop_reason = "created"`, and the concrete next step `houmao-mgr agents single --agent-id <agent-id> start`. Note that no tmux session, provider process, or gateway listener was started, and no interactive tmux attach runs.

If the request does not map cleanly to these steps, use the native planning tool to build a step-by-step plan from **Command Shapes and Options** and the user request, then execute the plan.

## Command Shapes and Options

```bash
<chosen houmao-mgr launcher> project agents create --profile <profile> [--name <agent-name>] [options]
<chosen houmao-mgr launcher> project agents create --specialist <specialist> --name <agent-name> [options]
```

Supported birth-time options match `project agents launch` (including `--agent-id` / `--agent-id-mode`, `--mode`, `--headless-display-style`, `--headless-display-detail`, `--tmux-server` / `--tmux-socket-path`, `--session-name`, `--workdir`, `--executor`, `--auth`, `--model`, `--reasoning-level`, `--no-gateway`, `--gateway-port`, `--gateway-background`, `--gateway-admin-seed`, `--plugins-config`, `--gateway-access-config`, `--mail-transport`, `--mail-root`, `--mail-account-dir`, `--managed-header` / `--no-managed-header`, `--managed-header-section`, and `--tool-params`), except `--env-set` is rejected.

## Guardrails

- DO NOT pass `--env-set` to `project agents create`; store durable env defaults in the profile or use `project agents launch` for one-off live env overrides.
- DO NOT run `create` against an existing `agent_id`; `create` fails without mutating existing owners (use `houmao-shared-routines->houmao-agent-instance->rebuild()` on a `stopped` home or `houmao-shared-routines->houmao-agent-instance->remove()` before fresh creation).
- DO NOT expect `agents global list` (default `active` filter) to show a newly created agent; verify with `agents global list --state stopped` or `--state all`.
- DO NOT claim `create` starts a live provider, tmux session, web server, or gateway listener.
