# Send Raw Control Input

Use this action only when the user needs exact raw control input delivered through a live gateway and the work must not be treated as a prompt turn.

## Workflow

1. Use the `houmao-mgr` launcher already chosen by the top-level skill.
2. Recover the target selector and raw key sequence from the current prompt first and recent chat context second when they were stated explicitly.
3. If the target selector or key sequence is still missing, ask the user in Markdown before proceeding.
4. When the current context does not already confirm live gateway availability, run `agents single ... gateway status` or `agents self gateway status` first.
5. Use `agents single ... gateway send-keys` or `agents self gateway send-keys` for the exact raw key delivery.
6. Use `agents single ... gateway tui state|history` or `agents self gateway tui state|history` when the task needs the exact raw gateway-owned TUI state before or after the key sequence.
7. If the caller is already operating through the pair-managed HTTP API, use `POST /houmao/agents/{agent_ref}/gateway/control/send-keys`.
8. Report the submitted sequence and any relevant visible gateway-owned TUI outcome.

If the request does not map cleanly to this workflow, use the native planning tool to build a step-by-step plan from the owning skill, this procedure, its constraints, available references, and the user request, then execute the plan.

## Command Shape

Use:

```text
<chosen houmao-mgr launcher> agents single --agent-name <name> gateway send-keys --sequence "<[Escape]>"
```

Common raw-input cases:

- slash-command menus
- arrow navigation
- `Escape`
- partial typing without an implicit final `Enter`
- exact literal sequences with `--escape-special-keys`

## Guardrails

- DO NOT redirect raw control-input work to `agents single ... control prompt` or `agents self control prompt`.
- DO NOT claim that scoped `agents ... gateway send-keys` appends an implicit trailing `Enter`.
- DO NOT invent key names or edit the requested sequence unless the user explicitly asked for that transformation.
- DO NOT use `send-keys` for mailbox work or transport-neutral interrupt.
- DO NOT assume raw control input is safe when the live gateway is unavailable.
