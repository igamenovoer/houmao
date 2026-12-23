# Proposal

## Why

Houmao currently needs [five patches on CCCC 0.4.56](https://github.com/igamenovoer/houmao/blob/1ed5f363626370df78748f114c8dbbc3fd1287da/extern/tracked/cccc-receiver/upstream.json) to connect agents, and the progress recorder uses an operation [removed in 0.4.69](https://github.com/ChesterRa/cccc/blob/v0.4.69/docs/release/v0.4.69_release_notes.md). Stock [CCCC 0.4.85](https://github.com/ChesterRa/cccc/releases/tag/v0.4.85) exposes local messaging APIs that let Houmao own its coordination rules and upgrade CCCC independently.

## What Changes

- **BREAKING** Deploy one authenticated `houmao-cccc-gateway` in CCCC's trust domain. Both the agent gateway plugin and the standalone CLI call this service. Only this service accesses the stock daemon over private Unix IPC.
- Support agents under other OS accounts on the same host or container and agents on other hosts or containers. Use authenticated local requests or HTTPS across domains. Operators control access to the CCCC socket and native services.
- Authenticate clients, authorize each operation and bind the sender to a preprovisioned Group and Actor registration at the CCCC gateway. Keep Houmao identity rules out of CCCC.
- Preserve `houmao-mgr agents self chat` and `houmao-mgr agents self cccc-mail`. The agent gateway handles readiness, count-only notices, push and scheduled pull.
- **BREAKING** Keep `houmao-cccc` for standalone clients. Replace provider-direct `--direct-profile` with `--profile NAME` targeting the shared service. Support explicit chat and deferred Mail without a running agent gateway. Replace direct claims and batch receipts with the shared inbox and per-message acknowledgment.
- Move registration ownership, unread state, notice decisions, operation receipts and Houmao progress into the shared service. CCCC retains message bodies, native delivery facts, replies and the Mail cursor. Expose incomplete evidence and uncertain writes.
- Qualify both client paths on stock CCCC before removing the receiver patch series, grant tooling and separate progress server.

## Capabilities

### New Capabilities

The existing receiver and binding capabilities cover the new service and its clients.

### Modified Capabilities

- `cccc-external-receiver` defines the shared service, private upstream transport, intake, recovery and evidence.
- `cccc-gateway-binding` defines client authentication, server-side Actor bindings, profiles and deployment boundaries.
- `cccc-chat` covers managed and standalone operations, scoped handles, unread state and progress.
- `cccc-deferred-mail` covers the shared cursor, serialized consumption and recovery across clients.
- `gateway-plugin-api` preserves private plugin state and separates managed notification authority from ordinary client access.
- `agent-gateway-reference-docs` explains both deployment topologies, operator responsibilities and compatibility checks.
- `docs-cli-reference` distinguishes the shared service, standalone profiles and managed commands.
- `houmao-adv-usage-pattern-skill` explains command selection and notification limits.

## Impact

The [optional distribution](../../../packages/houmao-cccc/) supplies both executables and the existing plugin and manager contributions. Operators deploy the service beside stock CCCC, enroll clients and replace receiver credentials. The [service tools](../../../tools/cccc/), examples, references, runtime guidance and qualification suites change together. Existing native data stays in CCCC. Old grants, leases, direct claims and progress records have no automatic migration. No runtime build or source checkout is required.
