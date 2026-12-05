# Managed-Agent API

`/houmao/agents/*` exposes discovery, observation, and control for managed agents. The shared registry records each agent's run mode and backend. Observation uses the evidence available to the owner in that mode. Durable headless turn artifacts remain available through `/turns/*`.

The passive server resolves the selected agent and forwards protected live requests to its gateway. The runtime commits its permanent gateway mode at launch. A managed target whose listener is unavailable can expose saved evidence. A bare target accepts local manager operations on its host.

For the maintained server boundary that exposes these routes, use [houmao-passive-server](cli/houmao-passive-server.md). For passive-server listener and headless state layout, use the passive-server runtime layout section in that page. For the live sidecar HTTP surface that the managed-agent gateway routes project or proxy, use [Agent Gateway Reference](gateway/index.md).

## Route Families

| Surface | Routes | Applies to | Notes |
| --- | --- | --- | --- |
| Discovery and curated state | `GET /houmao/agents`, `GET /houmao/agents/{agent_ref}`, `GET /houmao/agents/{agent_ref}/managed-state`, `GET /houmao/agents/{agent_ref}/managed-history` | Managed agents with verified observations | Returns the operating mode, shared posture, and bounded history where supported |
| Curated detail | `GET /houmao/agents/{agent_ref}/managed-state/detail` | Managed agents with verified observations | Returns a common envelope with mode-specific detail |
| Mode-specific observation | `GET /houmao/agents/{agent_ref}/state`, `GET /houmao/agents/{agent_ref}/state/detail`, `GET /houmao/agents/{agent_ref}/history` | According to live capability | Use raw TUI state only for verified terminal surfaces. Web state uses the bound browser session. |
| Attributed work and verbatim control | `POST /houmao/agents/{agent_ref}/gateway/work-requests`, `POST /houmao/agents/{agent_ref}/gateway/control/prompt`, `POST /houmao/agents/{agent_ref}/gateway/control/interrupt` | Live gateway with the corresponding permission | Work quotes its text and attributes the caller. Control accepts an explicit dispatch policy. |
| Finalized usage | `GET /houmao/agents/{agent_ref}/usage` | Headless and qualified TUI sources | Returns stable accounting records, capability/collection health, and a resumable cursor; active turns are excluded |
| Gateway status, tracking, headless session, and notifier | `GET /houmao/agents/{agent_ref}/gateway`, `/gateway/tui/*`, `/gateway/control/headless/*`, `/gateway/mail-notifier/{channel}` | According to live capability | Each operation requires the selected listener and permission. |
| Email | `GET /houmao/agents/{agent_ref}/email/status`, `GET /houmao/agents/{agent_ref}/email/{channel}/messages`, `POST /houmao/agents/{agent_ref}/email/{channel}/{action}` | Live gateway with a configured channel | The signed list query carries the binding, filters, and cursor. |
| Lifecycle and saved turns | `POST /houmao/agents/{agent_ref}/stop`, `POST /houmao/agents/headless/launches`, `GET /houmao/agents/{agent_ref}/turns/{turn_id}`, `GET /houmao/agents/{agent_ref}/turns/{turn_id}/events`, `GET /houmao/agents/{agent_ref}/turns/{turn_id}/artifacts/{name}` | Authorized lifecycle or persisted headless authority | A saved turn ID identifies its status, events, stdout, and stderr. |

## Identity And Alias Resolution

`tracked_agent_id` is the canonical managed-agent identity returned by the API. Route lookups also resolve through explicit aliases when they are unique.

Supported aliases include:

- `tracked_agent_id`
- TUI `terminal_id`
- TUI `session_name`
- runtime `runtime_session_id` when present
- `agent_name`
- `agent_id`

Alias resolution applies to discovery, observation, stop, and the gateway and email operations. An ambiguous alias returns HTTP 409.

## Summary State

Use `GET /houmao/agents/{agent_ref}/managed-state` for orchestration, availability checks, and quick inspection across run modes.

The response includes:

- `identity`: transport discriminator plus managed-agent identity fields
- `availability`: coarse operability summary
- `turn`: shared current-turn posture and optional active turn id
- `last_turn`: shared coarse result summary
- `diagnostics`: structured availability or recovery details
- `control` and `capabilities` when the current owner supplies managed control evidence
- `mailbox`: redacted mailbox posture when the managed agent has mailbox support
- `gateway`: redacted gateway posture when gateway capability is known

Representative summary behavior:

- TUI agents expose coarse turn posture without requiring callers to interpret the raw tracked terminal payload.
- Headless agents expose coarse turn posture without requiring callers to read raw turn artifacts.
- For a managed target, live state requires the verified gateway. After listener loss the server reports saved identity, turn evidence, and unknown live readiness.
- `/managed-history` returns a bounded posture history where supported. Durable headless events remain on `/turns/*`.

### Local Manager State

`houmao-mgr agents single --agent-id <id> state` selects the registry record and checks its saved manifest before observing the runtime. The response keeps registry lifecycle in `identity.lifecycle_state`. In JSON, `publication` carries the recorded lifecycle timestamp and lease evidence. Read `availability`, `control.source`, `control.freshness`, and `control.observed_at_utc` for the observation. An active or fresh registry record confirms publication.

The selected runtime mode determines which evidence is available. A live managed gateway exposes native or terminal observations. When its listener dies, state reads use persisted evidence. The local manager can inspect the verified native owner of an explicitly bare target.

Headless state reads the saved turn outcome independently of current admission. Headless detail reports `tmux_session_live` and `can_accept_prompt_now` as `null` when the evidence cannot establish them. The normal prompt command checks admission at the selected owner.

## Detailed State

`GET /houmao/agents/{agent_ref}/managed-state/detail` returns the shared envelope with these fields.

- `tracked_agent_id`
- `identity`
- `summary_state`
- `detail`

`detail` is discriminated by `transport`.

### TUI Detail

The curated parser-backed TUI detail (`transport: "tui"`) includes these fields.

- `terminal_id`
- `canonical_terminal_state_route`
- `canonical_terminal_history_route`
- tracked `diagnostics`
- optional `probe_snapshot`
- optional `parsed_surface`
- tracked `surface`
- `stability`

The maintained raw passive TUI inspection surface is exposed through `/houmao/agents/{agent_ref}/state/detail`. When an attached gateway owns live tracking, the exact raw gateway-owned inspection surface is exposed separately through `/houmao/agents/{agent_ref}/gateway/tui/state` and `/houmao/agents/{agent_ref}/gateway/tui/history`.

A live gateway publishes tracked TUI state. Losing the listener leaves saved state available for inspection. Pre-existing legacy Codex `local_interactive` agents remain inspectable and stoppable with a deprecation warning, while ordinary Codex `tui` launches use the structured `codex_app_server_tui` backend.

### Structured Native TUI Detail

Structured native TUI backends (`codex_app_server_tui` and `hermes_tui`) report `transport: "native_tui"` in `/houmao/agents/{agent_ref}/managed-state/detail` and never install a terminal screen-scraping tracker. Control observations (`control`) report `source: "tui_native"`, live activity metadata (`activity_phase`, `last_activity_at_utc`, `activity_sequence`, and `active_tool_count`), `approval_pending` when an interactive `as_is` approval is awaiting human action in tmux, and `terminal_attachment` (`attached`, `detached`, or `unverified`) independently of `connection_ready`.

Automated prompt control, interruption, and usage attribution travel exclusively over the native owner transport while the tmux pane remains available for human handoff. Parser-only `/gateway/tui/*` routes and `/gateway/control/send-keys` return HTTP 501 (`error_code: "unsupported_capability"`, `supported_state_route: "/v1/status"`). For `codex_app_server_tui`, prompt control binds to the current thread, rejects per-turn model overrides because the Codex app-server uses the model bound to its current thread, and accepts optional positive finite `turn_timeout_seconds` and `inactivity_timeout_seconds` overrides.

### Headless Detail

Headless detail is execution-centric and intentionally does not fabricate TUI parser concepts. It includes:

- `runtime_resumable`
- `tmux_session_live`
- `can_accept_prompt_now`
- `interruptible`
- optional `chat_session` state with `current`, `startup_default`, and gateway-owned `next_prompt_override` when that view is sourced from a live gateway-backed control plane
- shared `turn`
- shared `last_turn`
- `active_turn_started_at_utc`
- `active_turn_interrupt_requested_at_utc`
- `last_turn_status`
- `last_turn_started_at_utc`
- `last_turn_completed_at_utc`
- `last_turn_completion_source`
- `last_turn_returncode`
- `last_turn_history_summary`
- `last_turn_error`
- optional redacted `mailbox`
- optional redacted `gateway`
- structured `diagnostics`

This route is the canonical rich inspection surface for managed headless agents when a caller needs current runtime posture without scraping `stdout`, `stderr`, or exit-code files.

`tmux_session_live` is diagnostic only. Terminal headless status, readiness for the next managed prompt, and last-turn timestamps reconcile from authoritative active-turn state plus durable turn artifacts such as the persisted `exitcode` file. `last_turn_completion_source` remains optional diagnostic metadata when it can be recovered.

For attached healthy headless gateways, passive-server reads live control posture from the gateway HTTP surface before building this response. Durable turn records and turn reconciliation still remain passive-server-owned when passive-server owns the headless agent.

### Web and Service Detail

Web detail reports availability, readiness, and the latest native turn while the gateway is live. Public discovery can include a browser handoff URL. Gateway loss limits observation to saved evidence.

The service detail schema reports supervisor liveness, native connection state, and request correlation separately. While a persistent service turn is active, control observations (`control`) also expose bounded live activity metadata (`activity_phase`, `last_activity_at_utc`, `activity_sequence`, and `active_tool_count`), and request snapshots expose `activity` (`ServiceTurnActivityV1`) with chunk counters and active tool counts. Service turns default to unbounded execution budgets while the native connection and owner heartbeats remain healthy; callers can specify positive finite `turn_timeout_seconds` or `inactivity_timeout_seconds` overrides on service prompt submissions to request active native cancellation (`interrupted`) before uncertainty. Read `capabilities.operations` to determine what the selected adapter supports.

## Work and Control

Post `{"text":"Review PR 42"}` to `/houmao/agents/{agent_ref}/gateway/work-requests` to submit attributed work. The receiving gateway derives the caller from verified proof or its anonymous policy and quotes the task text. Requester authority does not grant verbatim control.

Post `{"prompt":"Inspect the workspace","dispatch":"immediate"}` to `/houmao/agents/{agent_ref}/gateway/control/prompt`, or `{"dispatch":"immediate"}` to `/houmao/agents/{agent_ref}/gateway/control/interrupt`. Use `queued` for an operation that supports durable admission. The gateway reports the accepted operation separately from native delivery or settlement. For qualified headless inputs, `execution.model` applies to the current turn.

The passive server returns HTTP 410 for detached submissions, generic request envelopes, and live attach/detach actions before it selects a target. A bare agent can sign work addressed to a gatewayed peer. It cannot receive attributed work.

## Gateway Lifecycle, Gateway-Mediated Requests, And Notifier Control

Selected-agent operations resolve the retained owner policy. With a keyed roster, the server checks the verified permissions or applicable default group. Verbatim prompts and interrupts require `agent.prompt.direct` and `agent.interrupt`. Qualified slash commands also require `agent.command.invoke`. Passive stop requires `agent.stop`. Detailed state requires `agent.status.read` and `agent.state.detail.read`.

Use `GET /houmao/agents/{agent_ref}/auth/endpoint` to retrieve the target generation, current passive listener, and challenge path. For a signed call, request proof at that path and sign the exact passive method, path, query, and body. The typed `PassiveServerClient` checks the endpoint and challenge against its configured target before signing.

The passive server rechecks the admitted decision before direct disclosure or handoff. When it forwards an operation, it creates a short-lived, one-use relay for the exact downstream request and live gateway instance. The receiving gateway rechecks the caller's current authority. An unsigned open-mode request keeps anonymous attribution, and enrolling the first admin ends earlier open-mode grants even if the roster later becomes empty.

HTTP 401 supplies the proof challenge. HTTP 403 indicates insufficient permission, and HTTP 503 indicates unavailable policy. A live operation against a bare or dead target returns HTTP 502 with its recovery code.

Server-managed backing calls use their own owner-service credential for the exact internal request. The credential remains valid across changes to the client roster and can be used only with its configured target and operation. Keep the global passive-server administration surface isolated from remote publication. [Gateway Access and Remote Deployment](gateway/operations/access.md)

Managed-agent gateway routes project the same gateway status, raw TUI tracking state, prompt-note provenance hook, and notifier state used by the live sidecar.

The gateway status route reads the selected listener. A managed launch starts its gateway before reporting success. Pass `--no-gateway` to a new launch for permanent bare mode. If the gateway dies, recover through the selected agent’s lifecycle.

```bash
houmao-mgr agents single --agent-id "$AGENT_ID" state
houmao-mgr agents single --agent-id "$AGENT_ID" relaunch
```

`GET /houmao/agents/{agent_ref}/gateway/tui/state` proxies the raw `HoumaoTerminalStateResponse` exposed by the live gateway tracker for a parser-backed TUI agent.

`GET /houmao/agents/{agent_ref}/gateway/tui/history` proxies the gateway-owned bounded in-memory snapshot-history surface. This route is intentionally different from coarse managed-agent `/history` and from terminal transition `/history`: it returns recent raw tracked snapshots, capped in memory by the live gateway tracker.

`POST /houmao/agents/{agent_ref}/gateway/tui/note-prompt` records explicit prompt-note provenance on the live gateway tracker without enqueueing a gateway request.

Structured native TUI backends (`codex_app_server_tui` and `hermes_tui`) reject `/gateway/tui/state`, `/gateway/tui/history`, `/gateway/tui/note-prompt`, and `/gateway/control/send-keys` with HTTP 501 `unsupported_capability` and point callers to `/v1/status` (or `/houmao/agents/{agent_ref}/gateway`).

`POST /houmao/agents/{agent_ref}/gateway/control/send-keys` proxies the live gateway raw control-input route for supported terminal targets. It carries the same `<[key-name]>` grammar and `escape_special_keys` behavior as the direct gateway `POST /v1/control/send-keys` contract.

`GET`, `PUT`, and `DELETE /houmao/agents/{agent_ref}/gateway/mail-notifier/{channel}` inspect, configure, and disable the channel’s notifier. Status reports the effective appendix and context policy. An empty `appendix_text` clears the appendix.

Use `houmao-mgr agents self control prompt --text TEXT` inside a managed session or `houmao-mgr agents single --agent-id ID control prompt --text TEXT` from the host. Add `--dispatch queued` when the target supports durable admission.

## Email

`GET /houmao/agents/{agent_ref}/email/status` returns the configured channels and binding IDs. `GET /houmao/agents/{agent_ref}/email/{channel}/messages` requires `expected_binding_id` in the signed query. Supply filters such as `read_state=unread`, a page limit, and the returned cursor as needed. A changed binding or scope returns HTTP 409. Refresh status and restart the affected listing.

Use `POST /houmao/agents/{agent_ref}/email/{channel}/{action}` for `peek`, `read`, `send`, `post`, `reply`, `mark`, `move`, and `archive`. Keep the binding and opaque message reference from the selected channel. Receipts identify the confirmed action and mailbox scope. The gateway applies owner-file permissions to attachments. [Email commands](cli/agents-mail.md)

## Native Headless Lifecycle And Durable Turn Inspection

`POST /houmao/agents/headless/launches` launches a passive-server-managed native headless agent.

The resolved launch request requires:

- `tool`
- `working_directory`
- `agent_def_dir`
- `brain_manifest_path`
- `role_name`

Optional launch fields:

- `agent_name`
- `agent_id`
- `headless_display_style`
- `headless_display_detail`
- `mailbox`

`headless_display_style` defaults to `plain` and `headless_display_detail` defaults to `concise` for managed headless sessions. These controls affect live bridge rendering and later CLI replay semantics; they do not change the raw provider artifacts.

Managed launches require a healthy gateway. Select bare mode explicitly at creation when using the host manager.

For managed headless agents, durable post-turn inspection stays on the `/turns/*` family:

- Submit headless prompts through `/gateway/control/prompt`. Keep the returned turn reference for these saved reads.
- `GET /houmao/agents/{agent_ref}/turns/{turn_id}` reports persisted turn status
- `GET /houmao/agents/{agent_ref}/turns/{turn_id}/events` returns canonical semantic headless event records with normalized assistant, action, completion, provider, and session semantics
- `GET /houmao/agents/{agent_ref}/turns/{turn_id}/artifacts/stdout` and `/stderr` expose the durable raw provider artifacts directly

Managed headless execution writes artifacts under `<session-root>/<manifest-stem>.turn-artifacts/<turn-id>/`, using the turn ID returned by submission. Turn status, events, and usage recovery read that same manifest-owned directory. The passive server keeps authority and turn-index records under its own runtime root.

`/history` remains bounded and coarse even for headless agents. Durable headless detail lives on `/turns/*`, not on `/history`.

## Finalized Usage Accounting

`GET /houmao/agents/{agent_ref}/usage` exposes finalized usage through one maintained route for both server-managed headless agents and gateway-attached agents. It accepts `after`, an opaque stream cursor, and `limit`, between 1 and 500 with a default of 100.

The passive server selects the authoritative source before querying:

1. A matching persisted server-managed headless authority selects its runtime-session usage ledger. Reading finalized history works without a live controller or attached gateway.
2. Other resolved agents use the live gateway's `GET /v1/usage`. The passive server forwards pagination and preserves the gateway's record IDs, stream identity, capability, collection health, cursor, and continuation state. It does not ingest that agent's provider files or create a second accounting history.

A server-managed authority wins when both paths exist. A retained ledger remains addressable when the controlling headless process has gone away; live prompt control still requires a resumable controller.

The page shape is the shared [gateway usage contract](gateway/contracts/protocol-and-state.md#get-v1usage). Each immutable record identifies its runtime session, generation, managed or native-observed turn, provider identity, final outcome, and available token/cost/timing measurements. Missing measurements remain explicitly unavailable. Qualified TUI usage uses structured native evidence, while unsupported or session-only sources return explicit capability limitations.

Clients keep both the stream identity and the cursor between polls. A simple polling loop follows this sequence:

```text
after = saved_cursor_or_none
page = GET /houmao/agents/{agent_ref}/usage?limit=100[&after=after]
for each previously unseen record_id in page.records:
    consume its available measurements with their scope and inclusion semantics
persist consumed record_ids and page.next_cursor together
after = page.next_cursor
if page.has_more:
    fetch the next page immediately
else:
    wait until the next poll, keeping after even when page.records is empty
```

Commit consumer progress together with processed record identities so retrying a response does not count a turn twice. `has_more = false` identifies the current end, not the end of the stream's lifetime. Older turns that finalize late enter at a new later position. Provider-chat resets preserve the runtime-session stream; a new stream rejects the old cursor rather than silently replaying a different history.

Resolution returns 404 for unknown agents and 409 for ambiguous references. A non-server-managed agent needs an attached reachable gateway; missing or unreachable gateways return 502. Upstream pagination validation returns 422, and incompatible or unreadable usage storage returns 503. Unavailable accounting and degraded collection remain normal capability responses when finalized storage is readable.

See [Usage Records](run-phase/usage-records.md) for metric provenance, deduplication, partial outcomes, source qualification, and accounting limitations.

## CLI Reference

The managed-agent API routes are also reachable through the `houmao-mgr` CLI:

- [scoped agents gateway](cli/agents-gateway.md) — gateway lifecycle and explicit live-gateway request commands
- [scoped agents turn](cli/agents-turn.md) — saved headless turn inspection
- [scoped agents mail](cli/agents-mail.md) — managed-agent mailbox follow-up commands

Use scoped `control prompt` and `control interrupt` for live submission. The supported headless model and reasoning overrides apply to the selected turn.

## Source References

- [`src/houmao/passive_server/app.py`](../../src/houmao/passive_server/app.py)
- [`src/houmao/passive_server/client.py`](../../src/houmao/passive_server/client.py)
- [`src/houmao/passive_server/models.py`](../../src/houmao/passive_server/models.py)
- [`src/houmao/passive_server/service.py`](../../src/houmao/passive_server/service.py)
- [`src/houmao/server/models.py`](../../src/houmao/server/models.py)
- [`tests/unit/passive_server/test_app_contracts.py`](../../tests/unit/passive_server/test_app_contracts.py)
- [`tests/unit/passive_server/test_service.py`](../../tests/unit/passive_server/test_service.py)
