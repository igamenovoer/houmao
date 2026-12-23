# Gateway Troubleshooting

A managed launch succeeds after its gateway passes the health check. If startup fails, the manager cleans up the new body and its publication. Inspect the reported health error and the owner-side gateway log. A connection refusal can indicate a listener collision or an exited gateway. By default the local client bypasses ambient HTTP proxies.

## Recover a Managed Gateway

Use `houmao-mgr agents single --agent-id "$agent_id" state` to inspect saved state. Compare the manifest with the owner and generation before running `houmao-mgr agents single --agent-id "$agent_id" restart`. When the native body and original CCCC registration still match, recovery preserves the generation and its self key. Use `restart --full` to replace the generation. A bare agent requires a new managed `create` or `launch` (under a new identity or after `remove --force --purge`) to obtain a gateway.

Keep the owner policy and private keys under the execution owner's account. A missing key or revoked enrollment requires owner recovery. [Access and Remote Deployment](access.md)

## Need Postmortem Evidence For A Gateway Route

`gateway.log` is still the first live tailing surface, but it intentionally stays compact. For richer local evidence, enable gateway diagnostic logging in the gateway root's `desired-config.json` before the next managed gateway startup:

```json
{
  "schema_version": 1,
  "desired_diagnostic_logging": {
    "enabled": true,
    "max_bytes": 1048576,
    "backup_count": 5
  }
}
```

After the gateway restarts, structured diagnostic entries are written to `<session-root>/gateway/logs/diagnostics/gateway-diagnostic.log`, with rotated backups such as `gateway-diagnostic.log.1`. These entries capture HTTP completion status, request-body validation failures, mailbox facade starts/successes/failures, and selected queue/control/reminder/notifier warning or error paths.

Diagnostic logs are cleanup-sensitive log artifacts. They are not authoritative queue or notifier state. Use `queue.sqlite` for queued request records and notifier audit rows, `events.jsonl` for append-only gateway events, and `state.json` for the latest status snapshot. Diagnostic logs also avoid mailbox bodies, raw prompts, attachment contents, authorization headers, cookies, bearer tokens, credential material, and environment secrets by default.
