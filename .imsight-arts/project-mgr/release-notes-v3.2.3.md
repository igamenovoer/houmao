## Web Turn Liveness, Configurable Timeouts, and Native Receipt Recovery

Managed DSH Web and Kimi Web prompt turns no longer fail at a hardcoded 300-second ceiling. `turn_timeout_seconds` (for both Web modes) and `inactivity_timeout_seconds` (for DSH Web) now default to unbounded while the owned Web Host remains live, and callers can configure explicit finite budgets per prompt or at launch. When a configured budget expires on a live host, Houmao cancels the captured native turn first and settles as `interrupted` before falling back to `uncertain`. [DSH Web](https://igamenovoer.github.io/houmao/reference/run-phase/dsh-web/) · [Kimi Web](https://igamenovoer.github.io/houmao/reference/run-phase/kimi-web/)

During active DSH Web turns, the managed companion maintains bounded in-memory live activity (`activity_phase`, `active_tool_count`, `activity_sequence`, and `last_activity_at_utc`) without writing token streams to disk, and receipt polling avoids redundant disk rewrites. When an observer disconnects or a gateway restarts mid-turn, owner-admission reconciliation recovers `uncertain` DSH Web attempts automatically from verifiable native terminal receipts without replaying prompts.

## Emergency Interrupts, Reminder Pausing, and Idle Mail Arbitration

`POST /v1/control/interrupt` now targets verified connected Web hosts even while prompt admission is `blocked_reconciliation`, instead of failing with HTTP 503. Explicit gateway interruption pauses unpaused in-memory reminders by default (`pause_reminders: true`; pass `pause_reminders: false` or `--keep-reminders` to opt out) so overdue repeating reminders do not launch replacement turns while cancellation settles. [Gateway Reminders](https://igamenovoer.github.io/houmao/reference/gateway/operations/reminders/) · [Manager CLI](https://igamenovoer.github.io/houmao/reference/cli/houmao-mgr/)

Mail-notifier polls that defer with `busy_skip` during an active turn now record an in-memory pending-wakeup flag and wake promptly upon returning to idle ahead of overdue low-priority reminders, re-verifying live mailbox state before dispatch. [Gateway Mail Notifier](https://igamenovoer.github.io/houmao/reference/gateway/operations/mail-notifier/)

## Isolated Non-Root Web Agents, Startup MCP, and Fixture Hardening

Root controllers can run DSH Web children under an explicit non-root identity with empty supplementary groups, zero capabilities, explicit Web ports, preserved `0o011` ancestor traversal, and distinct permission-fence diagnostics, while projecting fixed HTTP MCP connectors into native startup configuration. Test fixture helpers now place redacted diagnostics inside `0o700` `diagnostics/` leaf directories without stripping ancestor traversal bits, handle explicit `--help` invocations cleanly, and demonstrate `57344` (`56k`) `max_output_tokens` in DeepSeek DSH templates.

## Installation

```bash
uv tool install 'houmao==3.2.3'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.2.3
```

[Compare v3.2.2 and v3.2.3](https://github.com/igamenovoer/houmao/compare/v3.2.2...v3.2.3)
