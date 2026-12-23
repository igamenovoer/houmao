# houmao-passive-server

Registry-first passive server for distributed agent coordination.

`houmao-passive-server` is the maintained server/API binary for Houmao. It discovers running agents from the shared registry, observes local tmux-backed agents, proxies requests to live agent gateways, exposes mailbox and memory proxy routes, and can own managed headless agents with durable turn records. It does not provide the retired standalone server compatibility surface and does not expose `/cao/*`.

## Synopsis

```bash
houmao-passive-server [OPTIONS] COMMAND [ARGS]...
```

## When to Use It

Use `houmao-passive-server` when you need a global HTTP authority for collecting, observing, or managing running Houmao agents from the shared registry. Operators launch local agents through `houmao-mgr project agents launch`. Passive-server then provides API-based discovery, observation, gateway proxying, mailbox proxying, and managed-headless turn handling.

Passive-server is not a Houmao project-bound command. It can start from any directory without a `.houmao` project overlay, and its durable state and registry target come from explicit root configuration, environment variables, or global defaults.

The packaged server/API command is `houmao-passive-server`. Historical standalone `houmao-server`, `houmao-cli`, and `/cao/*` workflows are removed from the maintained CLI/API surface.

## Commands

### `serve`

Start the passive server.

```bash
houmao-passive-server serve [OPTIONS]
```

| Option | Default | Description |
|---|---:|---|
| `--host TEXT` | `127.0.0.1` | Host address to bind. |
| `--port INTEGER` | `9891` | Port to listen on. |
| `--runtime-root PATH` | Global default | Runtime root for passive-server process state and passive-server-owned headless records. Precedence is `--runtime-root`, then `HOUMAO_GLOBAL_RUNTIME_DIR`, then the global default runtime root. |
| `--registry-root PATH` | Global default | Shared registry root used for discovery and passive-server-owned registry publish/remove calls. Precedence is `--registry-root`, then `HOUMAO_GLOBAL_REGISTRY_DIR`, then the global default registry root. |

Example:

```bash
houmao-passive-server serve --host 127.0.0.1 --port 9891
```

Isolated CI or demo state usually sets both roots:

```bash
HOUMAO_GLOBAL_RUNTIME_DIR=/tmp/houmao-runtime \
HOUMAO_GLOBAL_REGISTRY_DIR=/tmp/houmao-registry \
houmao-passive-server serve
```

### `offline-registry`

Start the separate authenticated offline membership, mail, and attachment service on the host that owns the filesystem store:

```bash
houmao-passive-server offline-registry \
  --config "$HOME/.local/state/houmao/offline-registry/service.json" \
  --host 127.0.0.1 --port 9892
```

`--config` is required and selects an owner-private configuration file. The listener defaults to `127.0.0.1:9892`. The configuration selects `registry_root`, `mailbox_root`, `admin_credential_file`, and `public_url`; see [Offline Registry Setup and Remote Access](../mailbox/operations/offline-registry.md) for initialization and private credential preparation. This service mode exposes no agent body lifecycle, gateway control, or shutdown routes. Remote agents use its configured API endpoint rather than mounting the host's store. Keep this configuration and all credentials outside the checkout.

## Root Resolution

Passive-server runtime state and shared-registry state are separate roots.

Runtime root precedence is:

1. `--runtime-root`
2. `HOUMAO_GLOBAL_RUNTIME_DIR`
3. the global default runtime root under the Houmao platform config home

Registry root precedence is:

1. `--registry-root`
2. `HOUMAO_GLOBAL_REGISTRY_DIR`
3. the global default registry root under the Houmao platform config home

Use `--runtime-root` or `HOUMAO_GLOBAL_RUNTIME_DIR` when you need to isolate passive-server process metadata and passive-server-owned headless state. Use `--registry-root` or `HOUMAO_GLOBAL_REGISTRY_DIR` when you need to isolate the shared registry that passive-server scans and mutates.

## Discovery Model

Passive-server is registry-driven. It scans the configured shared registry root for agents launched, joined, or managed by Houmao, then resolves those records into API targets. A discovered agent may expose local tmux authority, a live gateway, mailbox bindings, managed memory, or passive-server-owned headless authority depending on how that agent was created.

Agents are discoverable only when their launching authority and passive-server use the same shared registry root. For example, an agent launched with `HOUMAO_GLOBAL_REGISTRY_DIR=/tmp/a` will not appear in a passive-server that uses `--registry-root /tmp/b`.

Agent routes use `{agent_ref}` for either an exact agent id or an unambiguous agent name. Missing agents return `404`; ambiguous names return `409`. An address retained from earlier manual session adoption can resolve as offline, without gateway coordinates. A protected operation that selects a retired runtime returns `410`.

## Selected-Agent Access

The passive server resolves the retained owner policy before a protected operation. An unavailable policy returns HTTP 503. Discovery can lag a change in listener availability.

Discovery and proof endpoint metadata are public. The server admits each protected operation against the selected target’s current policy, including reads of saved turn artifacts.

For signed requests, get the canonical target and passive listener from `GET /houmao/agents/{agent_ref}/auth/endpoint`. Send `POST` to its `challenge_path` with `purpose` set to `caller`, the caller's public key fingerprint in `key_id`, and a `request` with the intended method, escaped path, raw query, and SHA-256 of the exact body bytes. Check the returned issuer, target, generation, listener, purpose, key and request before signing. Send the challenge ID in `Houmao-Challenge` and the signature in `Houmao-Signature`. [Gateway Access and Remote Deployment](../gateway/operations/access.md)

Python callers can pass a `GatewayClientBinding` to `PassiveServerClient` for this exchange. Bind it to the passive server's base URL and the expected agent and execution context. A bound client signs selected protected requests and leaves discovery calls unsigned.

The gateway verifies the one-use relay for the exact signed operation and listener. HTTP 401 supplies the passive challenge, HTTP 403 indicates insufficient authority, and HTTP 502 indicates the live gateway is unavailable. Retired submissions and lifecycle routes return HTTP 410 before target resolution.

For a server-managed gateway, passive launch provisions owner service authority for the current target's backing inspection, prompt handoff, and interrupt. This authority survives admin enrollment and is restricted to those backing operations on the selected managed controller. Keep the global passive listener on an owner-only interface or network, including its launch and shutdown routes. Publish the per-agent gateway through a verified HTTPS proxy for remote access. [Gateway deployment and trust](../gateway/operations/access.md)

## API Route Families

All maintained agent routes live under `/houmao/`. Root health is available at `/health` and identifies the service as `houmao-passive-server`.

### Health and Instance

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Health and service identity. |
| `GET` | `/houmao/server/current-instance` | Current passive-server process metadata, API URL, runtime root, and server root. |
| `POST` | `/houmao/server/shutdown` | Request graceful passive-server shutdown. |

### Agent Discovery

| Method | Path | Description |
|---|---|---|
| `GET` | `/houmao/agents` | List discovered registry-backed agents. |
| `GET` | `/houmao/agents/{agent_ref}` | Resolve one discovered agent by id or unambiguous name. |

### Passive Agent Observation

These routes select a native observation source from the agent's recorded mode and verified surface. Headless state reads active worker and exit evidence from the owner. Web state uses the bound native browser session. Service state uses native connection and request evidence supplied by the service adapter. Structured TUI backends (`codex_app_server_tui` and `hermes_tui`) report native control observation (`source: "tui_native"`) with independent `terminal_attachment` (`attached`, `detached`, or `unverified`) without attaching a terminal screen-scraping observer. Only parser-backed terminal UIs (such as Claude or Kimi, or a pre-existing or `HOUMAO_CODEX_LEGACY_TUI_TRACKING`-forced legacy Codex `local_interactive` agent, which emits a retirement warning) install `AgentTuiObserver` and supply terminal-parser diagnostics.

| Method | Path | Description |
|---|---|---|
| `GET` | `/houmao/agents/{agent_ref}/state` | Compact observation for the recorded mode. |
| `GET` | `/houmao/agents/{agent_ref}/state/detail` | Canonical raw TUI detail or structured native TUI, headless, service, or Web detail. |
| `GET` | `/houmao/agents/{agent_ref}/history` | Recent native Web or parser-backed TUI observations. |
| `GET` | `/houmao/agents/{agent_ref}/managed-state` | Curated managed-agent summary with operation capabilities and available control evidence. |
| `GET` | `/houmao/agents/{agent_ref}/managed-state/detail` | Detail discriminated by `detail.transport` (structured TUI uses `native_tui`; parser-backed TUI uses `tui` and links to the raw route). |
| `GET` | `/houmao/agents/{agent_ref}/managed-history` | History from a supported mode-specific source. |

In a managed summary, `capabilities.operations` lists the available operation kinds, while `control` reports their current evidence. Only a parser-backed TUI exposes `send_keys`; structured TUI (`codex_app_server_tui`, `hermes_tui`), headless, Web, and service capabilities omit it. An operation can be supported while the current agent is busy or its native connection is unavailable.

A service response can report a live owner and an unavailable native connection at the same time. The following excerpt shows a stale service observation after a connection loss. Only a fresh, available native observation can report prompt readiness.

```json
{
  "availability": "unavailable",
  "identity": {
    "mode": "service",
    "native_surface": null
  },
  "control": {
    "source": "service_native",
    "freshness": "stale",
    "owner_available": true,
    "connection_ready": false,
    "can_accept_prompt_now": false,
    "native_session_id": "thread-last-known",
    "last_request_id": "request-last-known",
    "last_outcome": "uncertain"
  }
}
```

A source that has not initialized returns HTTP 503. An observation with missing completion evidence reports an uncertain outcome. Gateway loss limits managed observation to saved evidence.

### Gateway Proxy

Gateway routes forward operations to the selected live listener. A new create or launch selects the permanent mode. Use host-side `agents single ... restart` to recover a dead gateway.

| Method | Path | Description |
|---|---|---|
| `GET` | `/houmao/agents/{agent_ref}/gateway` | Gateway status. |
| `GET` | `/houmao/agents/{agent_ref}/gateway/native-home` | Authoritative native-home descriptor from the agent gateway. |
| `GET` | `/houmao/agents/{agent_ref}/gateway/control/refresh` | Passive skill/MCP capabilities, freshness, native boundaries, and health. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/control/refresh` | One observe-first refresh through the agent-owned gateway. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/work-requests` | Submit quoted, attributed work. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/control/interrupt` | Submit an immediate or queued interrupt. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/control/prompt` | Submit a prompt through live-gateway control. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/control/send-keys` | Send raw gateway control input (parser-backed TUI only; rejected on structured TUI, headless, service, and Web agents). |
| `GET` | `/houmao/agents/{agent_ref}/gateway/control/headless/state` | Inspect live headless control posture through the gateway. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/control/headless/next-prompt-session` | Set the next headless prompt-session selector through the gateway. |
| `GET` | `/houmao/agents/{agent_ref}/gateway/tui/state` | Gateway-owned parser TUI state (returns HTTP 501 on structured TUI backends such as `codex_app_server_tui` and `hermes_tui`). |
| `GET` | `/houmao/agents/{agent_ref}/gateway/tui/history` | Gateway-owned parser TUI state history (returns HTTP 501 on structured TUI backends). |
| `POST` | `/houmao/agents/{agent_ref}/gateway/tui/note-prompt` | Record explicit prompt provenance on the gateway parser tracker (returns HTTP 501 on structured TUI backends). |

Native-home and refresh projections use the shared [native refresh contracts](../gateway/operations/native-refresh.md). GET preserves normal pending/unknown observations as HTTP 200. POST preserves typed no-op, automatic, confirmed, busy, restart-required, unsupported, partial, and uncertain outcomes, including already-applied effects and native-only diagnostics. It accepts only `schema_version` and an optional finite positive `timeout_seconds` up to 120 seconds (default 30). A missing or unreachable gateway returns HTTP 502. The passive server makes no local freshness decision, reads no native home material, and performs no automatic attachment, restart, replacement process, or retry.

`PassiveServerClient.refresh_managed_agent_gateway_native()` returns typed non-success refresh outcomes. Its HTTP timeout adds ten seconds to the requested native budget for the gateway and passive-server hops. Transport, invalid-response, and scoped resolution errors remain exceptions with safe diagnostics.

### Gateway Memory Proxy

| Method | Path | Description |
|---|---|---|
| `GET` | `/houmao/agents/{agent_ref}/gateway/memory` | Managed memory summary. |
| `GET` | `/houmao/agents/{agent_ref}/gateway/memory/memo` | Read the agent memo. |
| `PUT` | `/houmao/agents/{agent_ref}/gateway/memory/memo` | Replace the agent memo. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/memory/memo/append` | Append text to the agent memo. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/memory/pages/tree` | List page-tree entries. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/memory/pages/resolve` | Resolve a page path. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/memory/pages/read` | Read a page. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/memory/pages/write` | Write a page. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/memory/pages/append` | Append text to a page. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/memory/pages/delete` | Delete a page. |

### Mail Notifier and Reminders

| Method | Path | Description |
|---|---|---|
| `GET` | `/houmao/agents/{agent_ref}/gateway/mail-notifier/{channel}` | Mail-notifier status. |
| `PUT` | `/houmao/agents/{agent_ref}/gateway/mail-notifier/{channel}` | Enable or reconfigure the mail notifier. |
| `DELETE` | `/houmao/agents/{agent_ref}/gateway/mail-notifier/{channel}` | Disable the mail notifier. |
| `GET` | `/houmao/agents/{agent_ref}/gateway/reminders` | List gateway reminders. |
| `POST` | `/houmao/agents/{agent_ref}/gateway/reminders` | Create reminders. |
| `GET` | `/houmao/agents/{agent_ref}/gateway/reminders/{reminder_id}` | Read one reminder. |
| `PUT` | `/houmao/agents/{agent_ref}/gateway/reminders/{reminder_id}` | Replace or update one reminder. |
| `DELETE` | `/houmao/agents/{agent_ref}/gateway/reminders/{reminder_id}` | Delete one reminder. |

### Mail Proxy

The email proxy preserves the channel and binding. The list query signs `expected_binding_id`, filters, and the cursor. A binding or scope conflict returns HTTP 409. Use the separate registry service for remote offline membership.

| Method | Path | Description |
|---|---|---|
| `GET` | `/houmao/agents/{agent_ref}/email/status` | Mailbox status. |
| `GET` | `/houmao/agents/{agent_ref}/email/{channel}/messages` | List mailbox messages. |
| `POST` | `/houmao/agents/{agent_ref}/email/{channel}/peek` | Peek at one message. |
| `POST` | `/houmao/agents/{agent_ref}/email/{channel}/read` | Read one message. |
| `POST` | `/houmao/agents/{agent_ref}/email/{channel}/send` | Send a message. |
| `POST` | `/houmao/agents/{agent_ref}/email/{channel}/post` | Post an operator-origin message. |
| `POST` | `/houmao/agents/{agent_ref}/email/{channel}/reply` | Reply to a message. |
| `POST` | `/houmao/agents/{agent_ref}/email/{channel}/mark` | Mark messages. |
| `POST` | `/houmao/agents/{agent_ref}/email/{channel}/move` | Move messages. |
| `POST` | `/houmao/agents/{agent_ref}/email/{channel}/archive` | Archive messages. |

### Managed-Agent Requests

| Method | Path | Description |
|---|---|---|
| `POST` | `/houmao/agents/{agent_ref}/stop` | Stop a target agent when the resolved authority supports it. |

### Passive-Server-Owned Headless Agents


| Method | Path | Description |
|---|---|---|
| `POST` | `/houmao/agents/headless/launches` | Launch a passive-server-owned headless agent. |
| `GET` | `/houmao/agents/{agent_ref}/turns/{turn_id}` | Inspect turn status. |
| `GET` | `/houmao/agents/{agent_ref}/turns/{turn_id}/events` | Read structured turn events. |
| `GET` | `/houmao/agents/{agent_ref}/turns/{turn_id}/artifacts/{name}` | Read a turn artifact such as stdout or stderr. |

## houmao-mgr Compatibility

`houmao-mgr` commands that accept pair-authority options can target passive-server. When no explicit port is supplied for a server-backed pair authority, manager code defaults to passive-server port `9891`.

Common examples:

```bash
houmao-mgr agents global list --port 9891
houmao-mgr agents single --agent-name <name> state --port 9891
houmao-mgr agents single --agent-name <name> control prompt --port 9891 --text "Summarize your status."
houmao-mgr agents single --agent-name <name> gateway status --port 9891
houmao-mgr agents single --agent-name <name> email list --channel offline --port 9891 --read-state unread
houmao-mgr agents single --agent-name <name> control prompt --port 9891 --text "Run the next step."
```

A managed target requires its live gateway. If it stops, inspect saved artifacts or run `houmao-mgr agents single --agent-id ID restart`. A bare target supports same-host immediate control and one-off email.

## Runtime Layout

Passive-server stores listener metadata and server-owned headless state under the selected runtime root:

```text
<runtime-root>/
  houmao_servers/
    <host>-<port>/
      run/
        current-instance.json
      managed_agents/
        <tracked-agent-id>/
          authority.json
          turns/
            <turn-id>/
              record.json
              stdout.jsonl
              stderr.txt
```

Passive-server reads and writes shared registry records under the selected registry root:

```text
<registry-root>/
  live_agents/
    <agent-id>/
      record.json
```

## See Also

- [houmao-mgr](houmao-mgr.md) — primary management CLI
- [Shared Registry Reference](../registry/index.md) — filesystem registry read by passive-server
- [Agent Gateway Reference](../gateway/index.md) — gateway subsystem proxied by passive-server
- [Managed Agent API](../managed_agent_api.md) — HTTP payload reference shared by manager-compatible routes
