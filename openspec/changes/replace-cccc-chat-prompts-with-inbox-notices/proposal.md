# Proposal

## Why

CCCC currently puts each addressed message’s body, metadata, and reply handle in a managed agent’s prompt. In the four-peer CUDA run, 49 addressed copies produced 43 prompts, and two peers needed help to discover how to read chat during an active turn. [Run evidence](../../../.imsight-arts/project-mgr/agent-driven-testing/reports/20261127T213318Z-oPsJskYv.md)

## What Changes

- **BREAKING** Replace automatic full-message prompts with a host-rendered unread count and a short, executable guide for listing, reading, and replying. Coalesce arrivals per bound recipient. A busy peer can use the gateway during its current turn.
- Make CCCC authoritative for addressed unread chat. The gateway lists bounded pages of message headers, retrieves any selected body in bounded chunks, and acknowledges an exact message explicitly. Separate storage, notice handoff, body retrieval, and recipient acknowledgment in receipts and tests.
- **BREAKING** Replace the managed gateway’s FIFO whole-batch peek/pop interface with an inbox. Push and scheduled pull control when the gateway learns about unread work. Explicit direct-profile pull retains its own lease and acknowledgment contract.
- Let the managed-self send CLI obtain the existing recipient-discovery token internally. Keep reply operation IDs, original parentage, instance selection, and registration checks. Teach the commands in installed help, agent skills, and live cases.
- Qualify the change with a real receiver, busy recipients, burst traffic, oversized messages, lost responses, and restarts. Update the self-organizing CUDA case to observe notification, retrieval, and acknowledgment independently.

## Capabilities

### New Capabilities

The existing chat and receiver capabilities own the inbox.

### Modified Capabilities

- `cccc-chat` defines the managed notice, inbox listing, bounded detail reads, acknowledgment, CLI guidance, and live agent acceptance.
- `cccc-external-receiver` defines durable recipient state, qualified notice-only gateway leases, paged reads, and recoverable acknowledgment.
- `cccc-gateway-binding` applies existing per-instance delivery settings to notices and scopes observation and recovery to the selected registration.
- `gateway-plugin-api` adds a bounded, host-rendered notice presentation on the ordinary ready-only dispatch path.
- `cccc-deferred-mail` defines coexistence of deferred Mail notices with chat inbox notifications and reads.

## Impact

The affected surfaces are the tracked [receiver patch series](../../../extern/tracked/cccc-receiver/upstream.json), the [CCCC plugin and CLI](../../../packages/houmao-cccc/src/houmao_cccc/), the [gateway renderer](../../../src/houmao/gateway/work_requests.py), packaged agent skills, and the CCCC instructional and integration suites. Deployment requires a matched receiver and gateway plugin that negotiate the new chat contract. Historical CCCC conversations remain available through authorized history and the CCCC UI.
