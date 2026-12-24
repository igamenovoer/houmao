# Kimi Web

Select `--mode web` with Kimi Code 2.6.0 or later. Houmao supervises `kimi web --no-open` in the private Kimi home. It verifies the owned host, native API, and exact session in the selected workspace before reporting readiness. The browser and gateway address that session through Kimi's native API. [Run Modes and Backends](backends.md)

```bash
houmao-mgr project agents launch --profile kimi-lab --mode web
houmao-mgr --print-json agents single --agent-id "$agent_id" open-browser
houmao-mgr agents single --agent-id "$agent_id" control prompt --text 'Inspect the workspace.'
```

For launch, restart, and stopped startup, Houmao prepares only the selected `KIMI_CODE_HOME`. It must be an existing absolute directory without symlinks. No DSH setup is required. If the supervisor cannot prepare the home, check the directory and configured native user and group. Startup reports the home variable without exposing private values.

The browser command reports the owner-local action with the same outcome fields in text and JSON.

```json
{
  "action": "open_browser",
  "detail": "Opened the native Kimi Web browser location.",
  "status": "ok"
}
```

The published browser surface contains a clean loopback origin and native session ID. `open-browser` opens the native UI from the owner execution context. The owning gateway's `/v1/web/enter` URL redirects to the verified Kimi Web destination with an empty admin roster and shows interactive sign-in with enrolled admins. The manager's `gateway web-entry` command also issues a one-time link under the live roster policy. [Gateway Access](../gateway/operations/access.md)

The gateway verifies the Kimi listener, host, and exact conversation before handing off to `/sessions/<id>` with Kimi's private token fragment. Browser checks on Kimi Code 2.6.0 and 2.7.2 confirmed that the UI authenticates with the fragment and removes it from the URL while opening the bound conversation. Houmao's native API binding is independent of the browser session.

## Sending While the Browser Is Active

The manager and gateway share one managed prompt reservation. The owner checks Kimi's live active prompt and pending queue immediately before sending. If it sees active or pending work, it refuses the ordinary prompt before sending. The browser can still start a turn after the check. In that case, Houmao reports the same prompt as queued if Kimi queues it. A lost response is reconciled using the original prompt identity.

After submission, the default Kimi Web prompt call waits for the native journal to record completion, interruption, or failure. A caller can set an explicit completion timeout. If the bound Kimi host exits before recording an outcome, Houmao reports that the outcome is uncertain.

The Kimi Web journal records command results and summaries of model requests. CCCC's presentation milestone stays unknown because those summaries omit the identities and contents of the exact messages sent to the model.

Select the model and permission posture at create or launch. Unattended startup requires `auto`. With `as_is`, choose `auto`, `yolo`, or `manual` in `tool_params.permission_mode`, or omit the field to use Kimi's native settings. Houmao applies the resolved mode to the exact native browser session before publishing it on fresh launch, `start`, and explicit `restart`. Browser changes to the live permission mode persist through observation and verified gateway recovery.

## Host Lifetime

A failed gateway limits the managed agent to saved observations until `agents single ... restart`. The next gateway verifies the same host and exact native conversation. `stop` closes the owned process. Set `--chat-session-mode exact --chat-session-id "$native_session_id"` on `start` or `restart` to preserve the conversation.
