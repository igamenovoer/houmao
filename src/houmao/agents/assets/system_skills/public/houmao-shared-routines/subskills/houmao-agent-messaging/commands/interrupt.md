# Interrupt A Managed Agent

Use this action only when the user wants the transport-neutral interrupt path for one already-running managed agent.

## Workflow

1. Use the `houmao-mgr` launcher already chosen by the top-level skill.
2. Recover the target selector from the current prompt first and recent chat context second when it was stated explicitly.
3. If the target selector is still missing, ask the user in Markdown before proceeding.
4. Use `agents single --agent-id <id> control interrupt`, `agents single --agent-name <name> control interrupt`, or `agents self control interrupt` for the default CLI path.
5. If the caller is already using the pair-managed HTTP API, use the managed-agent interrupt request surface under `POST /houmao/agents/{agent_ref}/gateway/control/interrupt`.
6. For TUI-backed managed agents, explain that ordinary interrupt means one best-effort `Escape` delivery through the resolved managed-agent control path.
7. Try the ordinary interrupt path even when currently reported TUI state looks idle because tracked TUI state can lag the live visible surface.
8. For headless managed agents, explain that ordinary interrupt targets active execution work and can return explicit no-op behavior when no headless work is active.
9. Report the interrupt result returned by the selected managed-agent surface.

If the request does not map cleanly to this workflow, use the native planning tool to build a step-by-step plan from the owning skill, this procedure, its constraints, available references, and the user request, then execute the plan.

## Command Shape

Use:

```text
<chosen houmao-mgr launcher> agents single --agent-name <name> control interrupt
```

Select one target by `--agent-id` or `--agent-name` on `agents single`. On `interrupt`, `--port` selects the pair transport for that target.

## Guardrails

- Use `--dispatch queued` when the caller requests durable admission. Immediate dispatch uses the supported native admission policy.
- DO NOT redirect ordinary TUI interrupt work to `agents single ... gateway send-keys` or `agents self gateway send-keys` merely to deliver `Escape`.
- DO NOT guess the target managed agent.
- DO NOT describe interrupt as a mailbox or lifecycle action.
- DO NOT claim that interrupt guarantees immediate provider termination; it is the supported managed-agent interrupt request path.
