# Spec Delta

## MODIFIED Requirements

### Requirement: Passive server provides a gateway request submission proxy endpoint

The attached-target passive adapter SHALL forward `POST /houmao/agents/{agent_ref}/gateway/work-requests` to `POST /v1/work-requests` with the original verified caller and typed text. It SHALL preserve durable acceptance and distinguish a missing target (404), ambiguous target (409), and missing gateway (502).

#### Scenario: Request submission forwards to the gateway and returns the accepted response

- **WHEN** an authorized caller submits a typed peer work request through the attached-target route
- **THEN** the selected gateway admits the original caller and its queue receipt is returned

#### Scenario: Request submission returns 502 when no gateway is attached

- **WHEN** that route has no attached target gateway
- **THEN** the adapter reports the missing gateway and does not implicitly submit through the detached authority

### Requirement: Passive server provides a gateway direct prompt-control proxy endpoint

The passive server SHALL expose `POST /houmao/agents/{agent_ref}/gateway/control/prompt` that resolves the agent, creates a `GatewayClient`, and forwards the request body as a `GatewayPromptControlRequestV1` payload to `POST /v1/control/prompt`.

For headless targets, the proxied request body MAY include optional structured `chat_session` with the same semantics as the direct gateway route:

- `mode = auto | new | current | tool_last_or_new | exact`
- `id` required only when `mode = exact`

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The adapter SHALL return the live result for the selected dispatch policy, including immediate native admission or the durable queue receipt.

Agent-not-found (404), ambiguous (409), and no-gateway (502) error handling SHALL follow the same pattern as the passive gateway status endpoint. If the live gateway itself refuses prompt control explicitly, including validation rejection of unsupported `chat_session` modes for a TUI target, the passive server SHALL return that refusal explicitly rather than converting it into queued acceptance.

#### Scenario: Direct prompt-control proxy forwards to the gateway and returns the live result

- **WHEN** the discovery index contains agent `abc123` with a live gateway
- **AND WHEN** a caller sends `POST /houmao/agents/abc123/gateway/control/prompt` with a valid `GatewayPromptControlRequestV1` body
- **THEN** the response status code is 200
- **AND THEN** the response body is the `GatewayPromptControlResultV1` payload from the gateway

#### Scenario: Direct prompt-control proxy returns 502 when no gateway is attached

- **WHEN** the discovery index contains agent `abc123` with no live gateway
- **AND WHEN** a caller sends `POST /houmao/agents/abc123/gateway/control/prompt` with a valid body
- **THEN** the response status code is 502

#### Scenario: Direct prompt-control refusal is forwarded explicitly

- **WHEN** the discovery index contains agent `abc123` with a live gateway
- **AND WHEN** a caller sends `POST /houmao/agents/abc123/gateway/control/prompt`
- **AND WHEN** the live gateway refuses that prompt-control request explicitly
- **THEN** the passive server returns that refusal explicitly
- **AND THEN** it does not claim that the prompt was accepted for later queued execution

#### Scenario: Structured headless session selector is forwarded unchanged through the proxy

- **WHEN** the discovery index contains agent `abc123` with a live headless gateway
- **AND WHEN** a caller sends `POST /houmao/agents/abc123/gateway/control/prompt` with `chat_session.mode = tool_last_or_new`
- **THEN** the passive server forwards that selector unchanged to the live gateway
- **AND THEN** the passive server does not reinterpret the selector as a passive-server-local session choice

#### Scenario: TUI new-session reset selector is forwarded unchanged through the proxy

- **WHEN** the discovery index contains agent `abc123` with a live TUI gateway
- **AND WHEN** a caller sends `POST /houmao/agents/abc123/gateway/control/prompt` with `chat_session.mode = new`
- **THEN** the passive server forwards that selector unchanged to the live gateway
- **AND THEN** the passive server does not reinterpret the selector as passive-server-local TUI control logic

#### Scenario: Explicit Dispatch Reaches the Same Authorized Effect

- **WHEN** a caller selects queued or immediate dispatch for a target prompt or interrupt
- **THEN** the passive adapter forwards the selected policy to the corresponding typed control endpoint, preserving current authorization and observed queue or native outcome

### Requirement: Passive server provides a mail status proxy endpoint

The passive server SHALL expose `GET /houmao/agents/{agent_ref}/email/status` that resolves the agent, creates a `GatewayClient`, and forwards the response from `GET /v1/email/status`.

The response body SHALL be a `GatewayMailStatusV1` payload.

Agent-not-found (404), ambiguous (409), and no-gateway (502) error handling SHALL follow the same pattern.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The forwarded summary SHALL preserve both optional bindings, canonical mail identity, binding revisions, and independent health. A gateway summary with neither channel configured SHALL remain a normal summary.

#### Scenario: Mail status returns the gateway's mailbox status

- **WHEN** the discovery index contains agent `abc123` with a live gateway that has mailbox bindings
- **AND WHEN** a caller sends `GET /houmao/agents/abc123/email/status`
- **THEN** the response status code is 200
- **AND THEN** the response body is the `GatewayMailStatusV1` payload

#### Scenario: Mail status returns 502 when no gateway is attached

- **WHEN** the discovery index contains agent `abc123` with no live gateway
- **AND WHEN** a caller sends `GET /houmao/agents/abc123/email/status`
- **THEN** the response status code is 502

### Requirement: Passive server provides a mail list proxy endpoint

The passive adapter SHALL forward `GET /houmao/agents/{agent_ref}/email/{channel}/messages` to `GET /v1/email/{channel}/messages`. It SHALL preserve the signed binding precondition, filter values, page cursor, status and typed errors. The successful response SHALL contain a bounded metadata page.

#### Scenario: Acceptance criteria

- **WHEN** a caller requests a page for one channel and verified binding
- **THEN** the gateway and proxy both return the same metadata and continuation

#### Scenario: Mail list forwards to the gateway and returns messages

- **WHEN** a caller requests unread online mail with `read_state=unread`
- **THEN** the proxy forwards the typed query and returns the selected gateway’s authorized metadata without retrieving bodies

### Requirement: Passive server provides a mail send proxy endpoint

The passive server SHALL expose `POST /houmao/agents/{agent_ref}/email/{channel}/send` that resolves the agent, creates a `GatewayClient`, and forwards the request body as a `GatewayMailSendRequestV1` payload to `POST /v1/email/{channel}/send`.

The response body SHALL be a `GatewayMailActionResponseV1` payload.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The channel SHALL be explicit, validated as `offline` or `online`, and forwarded unchanged. The proxy SHALL preserve scoped references and structured binding/scope failures without selecting a canonical-address fallback or keeping a second mailbox state store.

#### Scenario: Mail send forwards to the gateway and returns the action response

- **WHEN** the discovery index contains agent `abc123` with a live gateway
- **AND WHEN** a caller sends `POST /houmao/agents/abc123/email/{channel}/send` with a valid `GatewayMailSendRequestV1` body
- **THEN** the response status code is 200
- **AND THEN** the response body is the `GatewayMailActionResponseV1` payload from the gateway

### Requirement: Passive server provides a mail post proxy endpoint

The passive server SHALL expose `POST /houmao/agents/{agent_ref}/email/{channel}/post` that resolves the agent, creates a `GatewayClient`, and forwards the request body as a `GatewayMailPostRequestV1` payload to `POST /v1/email/{channel}/post`.

The response body SHALL be a `GatewayMailActionResponseV1` payload.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The channel SHALL be explicit, validated as `offline` or `online`, and forwarded unchanged. The proxy SHALL preserve scoped references and structured binding/scope failures without selecting a canonical-address fallback or keeping a second mailbox state store.

#### Scenario: Mail post forwards to the gateway and returns the action response

- **WHEN** the discovery index contains agent `abc123` with a live gateway
- **AND WHEN** a caller sends `POST /houmao/agents/abc123/email/{channel}/post` with a valid `GatewayMailPostRequestV1` body
- **THEN** the response status code is 200
- **AND THEN** the response body is the `GatewayMailActionResponseV1` payload from the gateway

### Requirement: Passive server provides a mail reply proxy endpoint

The passive server SHALL expose `POST /houmao/agents/{agent_ref}/email/{channel}/reply` that resolves the agent, creates a `GatewayClient`, and forwards the request body as a `GatewayMailReplyRequestV1` payload to `POST /v1/email/{channel}/reply`.

The response body SHALL be a `GatewayMailActionResponseV1` payload.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The channel SHALL be explicit, validated as `offline` or `online`, and forwarded unchanged. The proxy SHALL preserve scoped references and structured binding/scope failures without selecting a canonical-address fallback or keeping a second mailbox state store.

#### Scenario: Mail reply forwards to the gateway and returns the action response

- **WHEN** the discovery index contains agent `abc123` with a live gateway
- **AND WHEN** a caller sends `POST /houmao/agents/abc123/email/{channel}/reply` with a valid `GatewayMailReplyRequestV1` body
- **THEN** the response status code is 200
- **AND THEN** the response body is the `GatewayMailActionResponseV1` payload from the gateway

### Requirement: Channel-selected lifecycle proxies cover the complete shared operation set

The passive server SHALL proxy the channel-selected email messages GET and the established peek, read, send, post, reply, mark, move and archive effects under `/houmao/agents/{agent_ref}/email/{channel}/`. Retain target-resolution and missing-gateway outcomes. Registry-host offline APIs SHALL retain their independent authority and availability.

#### Scenario: Wrong-channel reference remains an error

- **WHEN** a caller forwards an online message reference to an offline lifecycle route
- **THEN** the passive server preserves the gateway's scope rejection
- **AND THEN** it does not retry the operation on the online channel

#### Scenario: Registry inbox is available without a body gateway

- **WHEN** a stopped member has no live gateway
- **THEN** its live-gateway proxy reports the missing gateway
- **AND THEN** authorized registry-host offline mail access remains independently available

### Requirement: Passive Proxies Preserve Work Request and Control Authority

Attached gateway forwarding SHALL use typed work, prompt and interrupt paths and preserve the original caller, target, query/body and exact required permissions through the owner-local relay. Direct native commands and raw control SHALL retain their distinct authorization.

#### Scenario: A requester reaches Bob through the passive server

- **WHEN** Alice signs the typed work-request operation on Bob's attached gateway proxy with `agent.request.submit`
- **THEN** Bob's gateway receives the typed request with Alice's verified authority
- **AND THEN** the proxy returns the original acceptance or refusal with its request identity when available

#### Scenario: A new peer uses Bob's default through the passive server

- **WHEN** a new peer submits a typed work request without proof or Bob-side enrollment through Bob's passive proxy, and Bob's keyed policy defaults to `agent-requester`
- **THEN** passive ingress admits the exact request under Bob's default policy and relays anonymous provenance
- **AND THEN** the receiving gateway checks the default authority against current policy before admitting the request

#### Scenario: Relayed default authority is no longer current

- **WHEN** the passive ingress admits a work request under Bob's default but current policy withdraws that authority before gateway admission
- **THEN** the gateway refuses the relayed request before native work

#### Scenario: A proxy request submits invalid caller proof

- **WHEN** an otherwise permitted work request includes invalid proof
- **THEN** passive ingress refuses it before producing an owner-local relay

#### Scenario: A requester attempts a direct prompt through the passive server

- **WHEN** Alice presents only work-request authority for a direct prompt through the passive proxy
- **THEN** admission refuses the direct effect before owner-local relay or native work

#### Scenario: A slash command arrives through proxied direct input

- **WHEN** a signed proxy request uses direct input the selected target could interpret as a supported slash command
- **THEN** passive admission and gateway handoff check the matching command authority and any additional effects before native delivery

#### Scenario: A running target has no attached gateway for a work request

- **WHEN** Carol submits a typed work request to the passive gateway proxy for Bob while Bob's gateway is dead or Bob was launched barebone (`--no-gateway`)
- **THEN** the proxy reports the missing or dead gateway without queuing the request, falling back to local execution, or starting a native turn

## REMOVED Requirements

### Requirement: Direct Passive Work Requests Preserve Requester Authority

**Reason**: Detached direct-passive work-request bypasses are retired under permanent launch-time `gateway_mode`. Gatewayed agents accept remote work exclusively through their live gateway proxy and fail closed when dead; barebone agents have no gateway AuthZ perimeter and do not accept attributed `work submit`.

**Migration**: Launch target agents with the default gateway enabled and submit work through `/houmao/agents/{agent_ref}/gateway/work-requests` or `houmao-mgr agents single --agent-id <id> work submit`.

### Requirement: Direct Passive Work Requests Use Qualified Immediate Handoff

**Reason**: Direct detached passive work-request handoff is retired alongside `POST /houmao/agents/{agent_ref}/work-requests`.

**Migration**: Use the attached-gateway work-request proxy route for gatewayed targets and `relaunch` if the target gateway dies.

### Requirement: Direct Passive Input Retains Its Control Authority

**Reason**: Detached passive direct-control bypasses are retired so `houmao-passive-server` acts as host directory and authenticated live-gateway proxy without a parallel detached control plane.

**Migration**: Launch agents with the default gateway and forward control requests through `/houmao/agents/{agent_ref}/gateway/control/prompt` and `/control/interrupt`.
