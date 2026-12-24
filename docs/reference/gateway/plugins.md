# Gateway Plugin Author and Operator Guide

This page is for Python package authors who want to add an HTTP or external-service integration to a Houmao gateway, and operators who enable those packages. Plugins run as trusted Python code in the gateway process. Install them in the same Python environment as Houmao; changing Houmao's source code is unnecessary.

The public SDK is `houmao.gateway.plugins`, contract version `2`. A plugin owns a relative FastAPI router and an asynchronous resource lifespan. The gateway owns discovery, route admission, credentials, worker supervision, status, and dispatch to its single managed agent. [Gateway SDK declaration](../../../src/houmao/gateway/plugins/models.py)

## Install and Enable a Package

The independent notification example is a complete distribution. It imports only the public SDK. Its package metadata declares the Houmao dependency range and entry point below. [Example distribution](../../../examples/gateway-plugin/) · [Package metadata](../../../examples/gateway-plugin/pyproject.toml)

```toml
[project]
name = "houmao-example-notifications"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["houmao>=3.0.0rc1,<4"]

[project.entry-points."houmao.gateway_plugins"]
example-notifications = "houmao_example_plugin:definition"
```

Install a built wheel with the Python interpreter that runs Houmao:

```bash
python -m pip install houmao_example_notifications-0.1.0-py3-none-any.whl
```

Installation makes an implementation discoverable. It does not enable it. Create a YAML or JSON selection file:

```yaml
schema_version: 1
gateway:
  plugins:
    team-chat:
      implementation: example-notifications
      config:
        account: team-chat
        require_credentials: false
  max_event_bytes: 65536
  dispatch_timeout_seconds: 10.0
  startup_timeout_seconds: 10.0
  shutdown_timeout_seconds: 5.0
```

Choose the complete set at managed launch.

```bash
houmao-mgr project agents launch --profile "$profile" --plugins-config /absolute/path/plugins.yaml
```

Instance IDs match `[a-z][a-z0-9-]{0,62}`. Here, `team-chat` is an operator-selected instance ID; `example-notifications` is the installed implementation's entry-point name. Multiple instances can select one implementation with different accounts. Entry-point discovery inspects metadata, then imports only selected implementations. Ambiguous selected names, unsupported SDK versions, invalid settings, or import failures fail the affected instance with sanitized status.

The file is a complete replacement selection, rather than a patch. Omitting `--plugins-config` reuses the persisted selection. An explicit empty `plugins: {}` clears it on the next gateway start. Apply a changed plugin selection at a new managed launch. Code upgrades also require a gateway restart. The host does not replace live plugins in place.

## Implement the Public Contract

Return a `PluginDefinition` from the selected entry point. [Example plugin declaration](../../../examples/gateway-plugin/src/houmao_example_plugin/__init__.py)

```python
definition = PluginDefinition(
    config_model=NotificationConfiguration,
    binding_identity=lambda config: "example-account:" + config.account,
    create=NotificationPlugin.from_config,
    sdk_version=2,
)
```

Use a strict Pydantic configuration model that rejects unknown fields. `binding_identity` is a pure, deterministic function of the intended service account. It must not depend on credentials, passwords, or token contents. The host derives an opaque owner-specific binding ID from it.

The factory accepts `(context, validated_config)` and returns an object with `router: APIRouter` and `lifespan() -> AsyncContextManager[None]`. Construction prepares routes and immutable settings. Read credentials, open connections, and start workers inside the lifespan. The host starts that lifespan only after listener binding and route validation succeed.

| Context Capability | Purpose |
| --- | --- |
| `owner` | Immutable `agent_id`, `runtime_session_id`, and optional `agent_name` for the gateway owner. |
| `instance_id`, `binding_id` | Host-selected instance and stable owner/account binding identities. |
| `listener` | Optional resolved host, port, and base URL supplied during post-bind activation. |
| `events.wait_until_ready(timeout_seconds=...)` | Observe readiness for the current body. Return a context-bound observation or `None` on timeout. |
| `events.validate(event)` | Validate the complete event and its projected prompt without reserving admission. |
| `events.dispatch(event)` | Await immediate confirmed handoff of one ordinary notification, or receive `PluginDispatchError`. |
| `workers.start_soon(name, worker)` | Start an asynchronous zero-argument worker under instance supervision. |
| `credentials.read()` | Reopen the selected private credential document during the active lifespan. |
| `state.path(relative_path)` | Resolve contained owner/binding-specific non-message state; reject escapes and symlinks. |
| `report_connection(state, retry_at=...)` | Publish `connected`, `unattached`, `reconnecting`, `degraded`, or `disconnected` without a health callback. |
| `log(event_code, fields=...)` | Report safe operational metadata; exclude messages, tokens, and credential values. |

Workers must await cooperatively and close connections when cancelled. Worker or lifespan failure marks the instance failed and disables its custom routes. The host cancels and drains workers on shutdown, within the configured deadline. A broken plugin does not stop core gateway routes or an unrelated healthy plugin.

These deadlines require cooperative code. A plugin that blocks the event loop or suppresses cancellation can prevent timely shutdown. Use asynchronous service clients, preserve cancellation, and repair a failed instance by restarting the gateway after correcting its package or configuration.

Connection health and lifecycle state are separate. For example, a running reconnect loop may report `reconnecting`. Status reads use host snapshots and do not call service APIs or plugin health callbacks.

The host converts untyped custom-handler failures before response emission into safe `503` errors. For streaming responses, catch provider exceptions inside the iterator and finish with a safe protocol error. After headers or chunks have been sent, the client has already received them. Streaming privacy and cleanup therefore require cooperative handling inside the plugin iterator.

## Keep Routes Inside the Instance

Declare paths relative to the instance, such as `/notify`. The host publishes them below `/v1/plugins/team-chat`. A plugin cannot replace `/health`, `/v1/control/prompt`, another instance's routes, or the host-owned `/_status` suffix.

Before activation, the host stages the complete candidate set. It checks HTTP methods and effective paths, including parameter-name aliases, static/dynamic overlaps, catchalls, and trailing-slash aliases. Every participant in a conflict fails; registration order does not choose a winner. Core and unrelated valid plugin routes remain available.

Do not mutate the application router, install global exception handlers, or expose another ASGI application. The supported extension surface is the staged instance router.

## Bind Credentials to the Owner and Account

A no-auth plugin can omit `credential_ref`. An authenticated integration selects one preprovisioned private JSON document:

```yaml
schema_version: 1
gateway:
  plugins:
    team-chat:
      implementation: example-notifications
      credential_ref:
        file: /absolute/private/path/team-chat.json
      config:
        account: team-chat
        require_credentials: true
```

Keep this credential document outside the checkout and project tree, owned by the current user, with mode `0600`. Do not put keys in tracked files, CLI arguments, logs, status, or the immutable plugin configuration. The selected path must be explicit and absolute. The reader rejects symlinks and unsafe ownership or permissions, and does not scan the filesystem or use ambient environment authentication.

The example checks that the selected document's `account` matches its configured account. Credential rotation updates that same selected file. Its `POST /refresh-credentials` endpoint accepts only `{}` and rereads that reference. It cannot select a new file, owner, account, or sender. Services that support owner-authorized joining can follow the same narrow rule; broader account administration belongs outside plugin routes.

Plugin state is scoped by logical owner, instance, and binding. Rebinding to another account creates a different state scope. Store cursors, connection metadata, or other non-message state there. Persisting an event payload to retry it later violates the immediate-dispatch contract.

## Dispatch Now or Return an Error

An inbound HTTP handler can use this pattern:

```python
@router.post("/notify", response_model=PluginDispatchResult)
async def notify(event: PluginEvent) -> PluginDispatchResult:
    try:
        return await context.events.dispatch(event)
    except PluginDispatchError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.to_detail()) from exc
```

`PluginEvent` contains a source correlation ID, plain text, and optional JSON metadata:

```json
{"source_event_id":"message-42","text":"Please inspect the latest build.","metadata":{}}
```

The owner comes from the context. Event input cannot override its agent ID, runtime session, sender account, target route, or credentials. The gateway bounds the entire event envelope before dispatch and applies ordinary readiness admission to the current agent body.

The SDK supports a fenced request through `PluginEvent.presentation`. A `PluginRequestPresentation` identifies the verified Group and Actor and carries an ordered list of `PluginRequestMessage` entries. The host writes the header, quotes the messages in one request fence, keeps correlation outside the prompt, and checks the complete rendering against `max_event_bytes`.

The CCCC chat receiver uses `PluginChatInboxNotice`. The SDK accepts an unread count, and the host uses the selected instance to render inbox, detail, and reply commands. The complete prompt fits the smaller of 1,024 UTF-8 bytes and `max_event_bytes`. CCCC records notice handoff and recipient acknowledgment independently. [CCCC inbox and notices](cccc.md)

A supervised receiver can call `await context.events.wait_until_ready(timeout_seconds=...)` and pass the returned observation to `await context.events.dispatch(event, readiness=observation)`. The observation is advisory and carries the identity of the current body. The host repeats its ready-only checks at dispatch. A readiness race returns `not_ready`, and a body replacement returns `body_replaced`. Both errors carry `dispatch_outcome="not_sent"` when they occur before admission. A revoked context ends the wait. For CCCC projections, a queued native receipt needs evidence that the exact prompt reached the current body before the dispatch can succeed.

| Outcome | Sender Observation | Sender Action |
| --- | --- | --- |
| Confirmed handoff to the same observed body | HTTP `200`, `{"disposition":"dispatched","source_event_id":"message-42"}` | Advance the source cursor or acknowledge the upstream event. |
| Body busy, not ready, or readiness uncertain | Retryable HTTP `409` | Retain the source event and make a new request later. |
| Plugin/body unavailable, dispatch timeout, or body death/replacement during the request | Retryable HTTP `503` | Retain the source event and make a new request later. |
| Invalid or unsupported input | Permanent HTTP `422` | Correct the request. |
| Gateway absent, process death, or connection loss | Connection failure or timeout | Apply the sender's retry policy. |

Success confirms handoff, rather than completion of the agent's work. Starting a worker or admitting work to an internal queue does not establish success. If the body dies or restarts after admission and before response finalization, the request fails and its payload is discarded. The gateway must not deliver a late result to a replacement body.

The gateway does not cache, queue, spool, or automatically resend plugin notifications. A plugin must preserve the same rule. Each retry is a fresh sender request evaluated against current readiness. Reconnecting a service client or restarting the gateway restores connection configuration, not undelivered payloads.

Adapters that cannot confirm actual handoff fail with `503`. Native headless execution uses a request-scoped launch fence and observes the provider child. Managed headless execution uses the same guarded synchronous execution boundary, bounded by the request deadline. The fence checks expiry, body generation, and the originating gateway process before a delayed launch; it contains no event payload.

`source_event_id` provides correlation, not a durable exactly-once guarantee. If the body accepted an event but the success response was lost, a sender retry may dispatch it again. A crash after a completed success response cannot change that response retroactively. The sender and service protocol must account for that ambiguity.

## Inspect and Operate the Host

With a valid empty admin roster, an unsigned gateway client can use the full set of supported plugin actions for the selected agent. Enrolled administrators have the same access in keyed mode. Other callers need the applicable permission on the selected resource. Use `GatewayClient.get_plugins()` and `GatewayClient.get_plugin_status("team-chat")` for host-owned status and `GatewayClient.request_plugin_json()` for a custom route. [Gateway Access and Remote Deployment](operations/access.md)

Status exposes implementation/distribution versions, SDK version, lifecycle, connection state, binding identity, worker names, and safe failure/conflict details. It excludes configuration contents, selected credential paths, and event bodies.

Declare each custom route with `openapi_extra=plugin_route_action("plugin.example-notifications.notify")` using the helper exported by `houmao.gateway.plugins`. The action starts with `plugin.`, then the installed entry-point name and a dot-separated operation. The host binds the action to the selected instance and its service binding. Missing or invalid declarations fail before resource activation. The host checks permission before returning plugin lifecycle errors.

For a scoped caller in keyed mode, enroll its key and grant the action through the selected agent's `houmao-mgr agents single access` commands. Use the bound instance resource, such as `plugin:team-chat:<binding-id>`, and the declared action together. A grant for `team-chat` leaves other instances to their own policy. The plugin uses its configured service identity for provider calls and keeps the HTTP caller's proof out of the plugin context.

Validated access settings enable plugin activation and ordinary background event delivery on broader listeners. Invalid required policy prevents startup before imports or worker activation. Workers use their configured service authority and preserve the existing readiness, current-body, and confirmed handoff checks.

For package upgrades or changed selection, update the installed plugin package or gateway configuration and apply via `agents single ... restart` (or `stop` + `project agents rebuild` + `start` when changing persisted `--plugins-config` overrides). SDK 2 requires explicit actions on all custom routes. Update and reinstall SDK 1 plugins during the authorization cutover, and provision the target's current policy before serving protected traffic.

## Qualification

The repository's [gateway plugin qualification tools](../../../scripts/qualification/gateway-plugins/) build independently installable fixture wheels and run installed Houmao from an external working directory. They check import isolation, explicit selection, owner/account isolation, route conflicts, lifecycle failures, immediate errors, and sender-owned retries. Dependency wheels must be provisioned before the offline run; missing dependencies are setup failures.

The example's [recorded installed wheel qualification](https://github.com/igamenovoer/houmao/blob/main/examples/gateway-plugin/qualification.md) includes sanitized artifact hashes, environment facts, gateway loss/recovery, cursor continuity, possible duplication after a discarded reply, and completed cleanup.

The example is a small notification integration, not an implementation of CCCC. Private upstream state, credentials, and participant administration do not become gateway-owned stores.

## Contribute Managed Commands

A bundled integration or third-party optional wheel publishes a `houmao.managed_commands` entry point named for its gateway implementation. The entry point exports a version-one `CommandContribution`. Import the public `ManagedCommand`, `CommandInput`, and `CommandContribution` models from `houmao.gateway.plugins`. Keep the contribution module independent of credential readers, provider clients, and live registration. The manager reads it to build nested offline help. An operation can declare static `corrections` keyed by public option, wire field, or error code. A write can declare its `uncertain_command` and `uncertain_action` to direct the caller to the original read-only evidence.

Each operation declares its ID, command segments, target, placement, HTTP method, instance-relative path, typed parameters, effects, return class, availability, and recovery guidance. Use `plugin_route_action(primary, *additional)` on the matching FastAPI handler. The host checks path parameters, body inputs, and the full set of declared permissions before mounting the instance. The host rejects conflicts within a namespace. A second installed instance receives its own route prefix and binding. Declare a typed `result_model` when results need a bounded projection on the client.

Use `houmao-mgr agents self --help` to explore the installed inventory. The verified agent's `agents self capabilities` command signs `GET /v1/capabilities` and returns the target generation, authorized commands and instance bindings. Each row includes the route, placement, return class, and observed readiness. Supply `--limit` and `--cursor` to page under the same authority. A use-time permission check applies even after successful discovery. [Managed Operation Reference](../cli/houmao-mgr.md)

## CCCC Service Authority

The CCCC integration (`houmao_cccc`) ships inside the core `Houmao` wheel (`uv tool install houmao`) while remaining isolated behind the public plugin SDK and inactive until explicitly configured. Its managed plugin is a client of `houmao-cccc-gateway`. The service runs beside stock CCCC and privately opens its Unix socket. Only the agent gateway applies agent readiness and prompt admission. Standalone `houmao-cccc --profile NAME` clients use the same service with their own credentials and no prompt path.

Each plugin instance selects an explicit service identity, binding and private enrollment credential. The service pins the owner, Group and Actor generations. An admitted host caller and the plugin's service enrollment retain separate attribution. CCCC data and control operations require a verified host caller even when general host policy grants anonymous administration. Worker leases permit only the managed notification and evidence actions provisioned for that client.

Shared unread state, cursor reservations and notice outcomes belong to the CCCC gateway. Plugins access them through authenticated operations. Private plugin paths retain only their own caller traces, handles, keys and settings. Clients need no shared directory, CCCC home or native Web credential. [CCCC Deployment](cccc.md)
