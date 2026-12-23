# Managed Gateway Lifecycle

Project agents and direct-profile agents start with a gateway. Launch waits for the listener and rolls back the agent if startup fails. The session manifest stores its permanent `gateway_mode`.

```bash
houmao-mgr project agents launch --profile writer --name writer --plugins-config "$PLUGINS_CONFIG"
houmao-mgr agents single --agent-name writer gateway status
houmao-mgr agents single --agent-name writer control prompt --text "Review the draft."
houmao-mgr agents single --agent-name writer restart
```

Use `--gateway-background` to place the listener in a background process. Supply the plugin selection, credential references, deployment configuration, and admin seed on `project agents create`, `project agents launch`, or `project agents rebuild`. A managed target's gateway owns live input, work, email, memory, files, and reminders. A dead listener returns a gateway-unavailable diagnostic. The manager can inspect persisted state, finalized usage, and saved turn logs. `restart` can preserve the original generation when it verifies the same body and original CCCC registration. Use `restart --full` for a fresh generation and signing key.

A `--no-gateway` launch creates a bare target. Immediate control runs locally on the same host and email uses a one-off shared-adapter client. A bare sender can address a managed peer's gateway. Starting the target in managed mode requires a new launch. Live `gateway attach` and `gateway detach` return corrective diagnostics.

An agent discovers its authorized gateway services with `houmao-mgr agents self capabilities`. Inspect the selected backend's native readiness separately with `houmao-mgr agents self state`. [Manager Command Reference](../../cli/houmao-mgr.md)
