# Submit and Inspect Turns

Use `houmao-mgr agents single --agent-id ID control prompt --text TEXT` for verbatim native input. Select `--dispatch queued` for durable admission on supported targets. Immediate control uses the backend's native readiness policy. The receipt identifies native pending input, queue acceptance, or handoff. A bare target supports immediate same-host control.

For headless execution, save the returned turn ID. Use `agents single --agent-id ID turn status`, `turn events`, `turn stdout`, or `turn stderr` with that ID to inspect its recorded artifacts. After a timeout, inspect those artifacts before another submission. Use `agents single --agent-id ID control interrupt` to request interruption.
