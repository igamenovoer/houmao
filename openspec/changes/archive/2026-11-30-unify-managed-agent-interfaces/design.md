# Design

## Context

The host already owns request authorization, Click’s manager tree, and instance-prefixed plugin routes. The optional CCCC wheel independently defines argparse commands and translates them into HTTP requests. The notice renderer hard-codes another version of those commands. Today’s inbox header contains an event ID, sender, mode, timestamp and byte length. Its separate detail operation pages the body. The provider send and history results can contain complete native events. [Manager command tree](../../../src/houmao/srv_ctrl/commands/agents/core.py) · [Host authorization](../../../src/houmao/gateway/operations.py) · [CCCC CLI](../../../packages/houmao-cccc/src/houmao_cccc/cli.py) · [Notice renderer](../../../src/houmao/gateway/work_requests.py) · [Inbox implementation](../../../packages/houmao-cccc/src/houmao_cccc/inbox.py)

The November 30 four-agent run verified 56 addressed copies and 17 explicit read acknowledgments. Its brief supplied exact send and reply commands. In retained run `message-handles-stoQugqv` (peer B, native journal rows 290–304), B tried `--mode notify`, received top-level help, opened send-specific help, and then succeeded. This design measures discovery separately from delivery. [Qualification](../../../docs/reference/gateway/cccc-acceptance.md) · [Test brief](../../../tests/instructional/agent-cccc-cuda-coop/helpers/prompts/common.md)

On baseline `1743ab56`, the parser failure can be reproduced before I/O with `pixi run --as-is houmao-cccc chat send --to peer-a --mode notify --operation-id example --text example`. The result identifies `--mode` and `not_sent` but directs the caller to root help. The new acceptance case requires a send-specific correction.

## Goals / Non-Goals

Managed agents choose an effect and target from `houmao-mgr`. Integrators can perform the same effect through one documented HTTP operation. Help works before credentials or a running gateway are available. The operation’s name predicts its effect, content size and next step on failure.

This change covers Houmao’s managed interfaces. Project provisioning, operator-only administration, explicit direct Actor integrations, native CCCC UI/ledger semantics and CUDA kernel selection keep their own authorities and purposes. Core memory, files, reminders and state keep their domain operations and adopt the discovery and feedback contract. Historical verification reports record the commands used at the time.

## Decisions

### 0. Component Boundary and Permanent Gateway Lifecycle Principle

Previously, `houmao-mgr`, optional plugin CLIs, `agent-gateway`, and `houmao-passive-server` overlapped without a general placement rule: gateways could be attached or detached mid-life, live gateway calls silently fell back to `manager_direct` or `tui_submission` (`authoritative: false`), and passive server duplicated detached control paths. That blur created state-machine complexity and a fail-open hazard whenever a protected gateway died.

Establish two orthogonal laws that govern every current and future capability:

**Law 1 — Permanent Launch-Time `gateway_mode` (No Live Attach or Detach, Zero Fallback).** Every managed launch records an immutable `gateway_mode` in the session manifest:

- **Gatewayed agent (`gateway_mode: managed`, default for all managed launches):** Launch starts the agent and its `agent-gateway` together as one coupled unit (preserving existing foreground auxiliary-window default on tmux with explicit `--gateway-background` opt-in). If gateway startup fails during a gatewayed launch, launch fails and cleans up rather than leaving a detached running session. The underlying brain, TUI, or Web process may restart behind a live gateway. After gateway loss, explicit owner relaunch may recover the original generation and self-signing key only after verifying the surviving native body and the original CCCC registration. Full relaunch creates a new generation and key. If the gateway later dies, the agent is **dead**: all live runtime operations fail closed with zero local or TUI fallback, any in-memory/queued gateway state is permanently lost, only persisted artifacts (manifest, last state snapshot, usage records, saved turn logs, offline mailbox roots) remain inspectable, and recovery requires restart (`relaunch`) or a new launch.
- **Barebone agent (`gateway_mode: bare`, explicitly requested via `--no-gateway`):** Never attaches to a gateway. Has no authorization perimeter (completely open to same-host OS callers), no credential or sandbox isolation, no background queues/loops/leases/plugins, and no CCCC access.
- Live `gateway attach` and `gateway detach` commands and endpoints are retired.

**Law 2 — Placement Rule (`houmao-mgr` vs. `agent-gateway` vs. Optional Plugin Wheel).** Place every feature by its authority and process-continuity boundary rather than by ad-hoc transport preference:

```mermaid
flowchart TB
    subgraph MGR["houmao-mgr (Host Control Plane + One-Off Client)"]
        CP["Host Control Plane\nlaunch/stop/relaunch/cleanup\nproject/admin/policy/mailbox slots\nself identity & persisted artifacts"]
        THIN["Thin Gateway Client\nAll live ops on gatewayed agents\nOffline help, signer, stdout/JSON, client op-ID"]
        BARE["Barebone One-Off Client (--no-gateway ONLY)\nOutbound sender (GW client or local bare prompt)\nOne-off email poll/send via shared adapter\nStatic bare capabilities summary"]
    end

    subgraph GW["agent-gateway + Gateway Plugins (Persistent Agent Server)"]
        PERIM["AuthZ Perimeter & Credential Isolation\nSSHSIG, self-key, open-admin, public ingress"]
        CORE["Core Live Runtime\ncontrol prompt/interrupt/keys, work submit,\nemail, memory, files, reminders, mail-notifier,\nusage, capabilities, web/terminal/AG-UI"]
        PLUG["Mounted Plugins (e.g. houmao-cccc)\nCCCC leases, push notices, handles,\npreview cache, chat & cccc-mail routes"]
    end

    subgraph DIR["Optional Direct CLI (e.g. houmao-cccc)"]
        DIRECT["Explicit provider-direct profile\nOutside Houmao managed-agent model"]
    end

    THIN -->|"Signed HTTP /v1/... (fail closed if GW dead)"| PERIM
    PERIM --> CORE
    PERIM --> PLUG
    BARE -->|"Target is gatewayed"| PERIM
    BARE -.->|"Target is bare (same-host unserialized)"| LOCAL["Local bare controller / shared mailbox adapter"]
```

| Capability Surface | Gatewayed Agent (`managed`, default) | Dead Gateway (`managed`, GW dead) | Barebone Agent (`bare`, `--no-gateway`) |
| --- | --- | --- | --- |
| Host lifecycle (`launch`, `stop`, `relaunch`, `cleanup`), `self identity`, persisted artifacts (`state` snapshot, `usage`, saved `turn` logs) | `houmao-mgr` Control Plane | `houmao-mgr` Control Plane (read-only artifacts & recovery) | `houmao-mgr` Control Plane |
| `agents self capabilities` | `GET /v1/capabilities` via gateway | Fail closed (`gateway_dead`) | Minimal static bare summary (`gateway_mode: bare`, no second policy engine) |
| Outbound sender to a gatewayed peer (`work submit`, `control prompt`, etc.) | `houmao-mgr` gateway client | Caller-side only; fails on dead target | `houmao-mgr` gateway client (same code path, zero duplication) |
| Inbound `work submit` (attributed, quoted) | `POST /v1/work-requests` | Fail closed (`gateway_dead`) | Unsupported (no gateway attribution/quoting) |
| Inbound `control prompt` / `control interrupt` | `POST /v1/control/prompt\|interrupt` (immediate or queued) | Fail closed (`gateway_dead`) | Same-host unserialized immediate local dispatch only (no queues, no auth) |
| `email` (`status`, `list`, `peek`, `read`, `send`, `reply`, `mark`, `move`, `archive`) | Gateway `/v1/email/*` only (no `manager_direct` or `tui_submission` fallback) | Fail closed (`gateway_dead`) | One-off client via shared `GatewayMailboxAdapter` under the process's own OS permissions (no sandbox/credential isolation; protected-binding rules still enforced; no `mail-notifier`) |
| `chat` and `cccc-mail` (CCCC plugin) | Gateway `/v1/plugins/{instance}/*` | Fail closed (`gateway_dead`) | Unsupported (managed CCCC requires gateway; standalone direct `houmao-cccc` stays external) |
| `files` mounts/leases, `reminders`, `mail-notifier`, `gateway send-keys`, `web-entry`, `terminal-entry`, `ag-ui` | Gateway only | Fail closed (`gateway_dead`) | Unsupported (require persistent daemon, leases, or AuthZ) |
| `memory` (`memo`, `pages`) | Gateway `/v1/memory/*` | Fail closed (`gateway_dead`) | Gateway-only (bare unisolated agents already have local file access; avoids dual memory engine) |
| `houmao-passive-server` runtime forwarding | Authenticated proxy to live gateway | Fail closed (gateway unavailable / dead) | No detached direct-control bypass; directory & lifecycle only |

**Rationale.** Treating the gateway as a permanent launch-time part of every full-fledged agent eliminates dynamic attach/detach transitions, prevents dead gateways from failing open into unauthenticated local execution, retires non-authoritative `tui_submission` mail fallback and detached passive-server control duplication, and keeps `houmao-mgr` a thin client for all gatewayed runtime operations while preserving a lightweight, clearly bounded `--no-gateway` mode for unisolated local one-off workflows.

### 1. One Operation Definition, Two Client Surfaces

Extend the existing gateway operation definitions and public plugin declarations. Each definition owns the stable operation ID, audience and target, canonical CLI segments, wire method/path, typed inputs and legal values, required effects, return class, availability source, a minimal example, and safe recovery actions. Bind the declaration to the real handler, parameter model and authorization selector. Check uniqueness by command path, method/path template and operation ID within the declared scope. The passive adapter forwards the same operation ID and policy. Hand-maintained CLI and OpenAPI tables have already drifted.

A package ships static, versioned command descriptions as distribution metadata/resources discoverable via a public entry point. Offline help reads those descriptions without starting the plugin, loading private configuration, obtaining a signer or opening a socket. The gateway mounts only explicitly selected compatible plugins. A core-only wheel retains all core commands and gives an installation hint for optional chat. An incompatible or conflicting contribution fails in isolation. Reuse the host’s route conflict checks and the manager’s eager-help path. Do not install a CCCC dependency in the core wheel. [Optional distribution](../../../packages/houmao-cccc/pyproject.toml) · [Plugin registration](../../../src/houmao/agents/realm_controller/gateway_plugin_routes.py) · [Manager invocation](../../../src/houmao/srv_ctrl/commands/invocation.py)

`agents self identity` uses verified local runtime authority and works without a gateway. On gatewayed agents (`gateway_mode: managed`), `agents self capabilities` calls policy-protected `GET /v1/capabilities` on that gateway and fails closed if the gateway is dead. On explicitly barebone agents (`gateway_mode: bare`), `agents self capabilities` returns a minimal static bare-mode summary (`gateway_mode: bare`, listing only local barebone one-off commands without introducing a second policy engine). The gateway response identifies the verified target, permitted instance and operation IDs, command templates, method/path, return class and readiness with a reason when known. Bound the result with `limit`, `cursor` and `next_cursor`. Names and routes for resources outside caller visibility stay private. Unsupported, disconnected, currently busy, and unknown are distinguishable. Use `agent.capabilities.read` on the target for catalog admission and filter entries under the actual caller’s effects. The managed client uses its verified self proof. A deliberately open roster follows its existing admission policy. Discovery conveys no grant. Check authorization again at use. Public `GET /v1/endpoint` keeps its minimal transport descriptor. A remote integration selects only a verified `--gateway-base-url` including any proxy prefix. Full resource URLs, previous listener generations, passive listener URLs and native CCCC origins cannot substitute for that base.

### 2. Make the Target and Effect Visible

| Intent | Managed CLI following `houmao-mgr` | Canonical gateway operation and authority |
| --- | --- | --- |
| Group communication | `agents self chat [--instance NAME] …` | The owning gateway’s selected Actor. `--to` names CCCC Actors and can repeat. `chat members` supplies the addressable identities. |
| Ordinary email | `agents self email list --channel online --read-state unread` | `GET /v1/email/{channel}/messages?read_state=unread`. A channel is `online` or `offline`. The verified binding precondition travels in the signed query as `expected_binding_id`. Listing yields bounded metadata. |
| Deferred CCCC Mail | `agents self cccc-mail [--instance NAME] consume` | `POST /v1/plugins/{instance}/mail/consume`. Explicitly consume a bounded ordered batch with a pinned expected cursor and operation identity. Preview, cursor inspection and decision lookup are separate effects. |
| Attributed work request | `agents single --agent-id ID work submit --text TEXT` | `POST /v1/work-requests` with `{"text":"…"}` under `agent.request.submit`. The selected peer quotes the request under its existing instructions. |
| Verbatim native input | `agents single --agent-id ID control prompt --text TEXT [--dispatch immediate\|queued]` | `POST /v1/control/prompt`. The manager maps `--text` to the existing typed `prompt` field. Immediate is the default. Durable queue admission, provider-native pending input and native handoff report distinct results. Existing prompt, native command, session selection and model override checks apply. |
| Public gateway notice | Public integration | `POST /v1/public/notices` retains bounded public input, public origin and the existing enablement policy. The public prompt operation remains independently scoped. |

Select a named instance once on the `chat` or `cccc-mail` group. A single authorized, configured instance suffices for an unqualified operation. Temporary disconnection never changes the selected Group. Multiple eligible instances require a selection for a new send or list. A message handle pins its original instance on the verified gateway. Reject an explicit mismatch before I/O. The manager verifies current self on each operation. Packaged skill workflows keep their existing fresh-identity gate. Ordinary invocations do not require the agent to fetch signers, endpoints, binding IDs or membership tokens manually.

Move ordinary email lifecycle commands to the `email` family for self and selected-agent management. Use `GET /v1/email/status` and `GET /v1/email/{channel}/messages` for status and listing. For the remaining established lifecycle actions use `POST /v1/email/{channel}/{peek,read,send,post,reply,mark,move,archive}` with the existing typed payloads. Each leaf has one verb and URL. Preserve read versus peek, operator-origin post, channels, address discovery, binding conflicts, receipt-only writes, pagination, attachments and read-only reconciliation. Status has its own aggregate contract. Channel-specific reads check the signed query or body against the current binding before exposing results. Binding management, mailbox administration, inbound policy and notifier control are separate operations.

Treat immediate prompt, queued prompt, raw keys, native turn evidence, and interrupt as distinct effects or dispatch policies. Move ordinary and explicit prompt submission to `control prompt` and surface the appropriate queue/native turn IDs. Headless event/stdout/stderr inspection remains available, including as persisted post-mortem artifacts when a gatewayed agent is stopped or dead. Expose the established interrupt effect as `control interrupt` (`POST /v1/control/interrupt`) with the applicable immediate/queued policy. Translate typed submissions internally into existing admissions and queue records. Remove displaced managed command spellings, live `gateway attach`/`detach`, `tui_submission` fallback, detached passive-server work-request/control bypasses, and public generic submission of those same effects. On a gatewayed agent, all live control and email operations route exclusively through its gateway and fail closed if the gateway is dead; local direct `control prompt`/`interrupt` (immediate, unserialized) and shared-adapter `email` execution apply only to explicitly `--no-gateway` barebone agents. A failed signed call cannot trigger alternate transport, public input, local-direct, or administrative fallback. Place the existing generic signed HTTP client under `houmao-mgr internals gateway call` for explicit integrations.

### 3. One Ordinary Chat Tree

All paths in this table are relative to `/v1/plugins/{instance}/chat`. Agent parameters use CLI kebab-case and the same typed wire field in snake_case. Only options for the current mode appear in help.

| Managed chat command | HTTP | Successful result |
| --- | --- | --- |
| `members` | `GET /members` | Addressable Actor identities and public membership facts |
| `inbox` | `GET /inbox` | Page of unread, addressed previews |
| `history` | `GET /history` | Page of Actor-visible ordinary chat previews |
| `preview HANDLE` | `GET /messages/{handle}` | One message’s metadata and preview |
| `get-body HANDLE` | `GET /messages/{handle}/body` | Complete original UTF-8 text |
| `send --to ACTOR --text TEXT [--request-reply]` | `POST /messages` | Storage status, new handle and operation ID |
| `reply HANDLE --text TEXT` | `POST /messages/{handle}/replies` | Storage status, new child handle and operation ID |
| `mark-read HANDLE` | `PUT /messages/{handle}/read` | Caller’s read status and handle |
| `mark-processed HANDLE` | `PUT /messages/{handle}/processed` | Caller’s recorded processing status and handle |
| `progress HANDLE [--recipient ACTOR]` | `GET /messages/{handle}/progress` | Bounded recipient facts, coverage, and newest-first attempt evidence |

A send’s public JSON fields are `to` (array), `text`, optional `request_reply` (default false) and the integration-supplied `operation_id`. A reply carries `text` and `operation_id`. The manager supplies that ID. Path handles select the message once. A fresh send uses the selected Actor and the service’s current connection fence internally. Text files or stdin, when used, populate the same text parameter. Eager help and status never echo text. Distinguish an infrastructure operator’s deliberate redelivery of an existing recipient attempt and restricted signature trace from routine `progress` and reconciliation. Keep these under separately authorized integration operations. Full provider-native event dictionaries are internal transport data.

### 4. Content Must Be Requested Explicitly

Compute `preview` from the first 50 Unicode code points of the exact stored text. Set `preview_truncated` iff another code point exists. Keep case, whitespace, CRLF, combining characters and terminal newlines. Do not append an ellipsis. `body_md5` is 32 lowercase hexadecimal digits computed over the complete original UTF-8 bytes, without a JSON wrapper, normalization or added newline. SHA-256, signing, scope checks and native event identity continue to secure integrity and authority. Two messages can share the same MD5 and still have distinct handles and effects.

Project outbound responses from an allowlist. Pages contain `messages` and `next_cursor`; a message row contains its handle, authorized sender, time, mode or ancestry as applicable, and the three preview fields. Lists retain both count and encoded-byte ceilings. A new filter or binding invalidates a cursor. Page break decisions account for escaping, digest and continuation overhead. Do not truncate a preview below its contractual length to fit a page. Return fewer complete rows or a typed minimum-budget error. Native Mail messages use their distinct deferred view. Send, reply, read/processed markers, progress, reconcile, and ordinary errors expose status and safe references only. HTTP and CLI apply the same rule even when the provider returns a whole native event. Check nested fields, error excerpts, fancy output, traces offered to ordinary agents, logs and notice text for accidental body echo.

The receiver’s inbox list lacks a preview and digest. Compute them privately on the Houmao side from verified text at send/reply or from bounded Actor-authorized history/detail pages on a cache miss. Cache only the preview, digest, byte length and immutable scoped native identity. Recheck current authorized event visibility before serving any cached value. Require content-preview authority as well as addressed-inbox listing authority before serving content to a former header-only caller. Bound concurrent fills and per-request work, and return a scoped continuation or explicit retryable unavailability on an unfinished fill. Never report a prefix hash as a full hash, silently skip a row, or equate a partial page with an empty inbox. History can reduce its private batch size on the receiver’s encoded-size rejection. A single unenumerable native history event produces a typed gap. The addressed inbox still supports independent handle selection. [Receiver protocol](../../../extern/tracked/cccc-receiver/PROTOCOL.md) · [Exact-event page semantics](../../../extern/tracked/cccc-receiver/patches/0005-managed-chat-inbox-notices.patch)

For `get-body`, validate every private page’s scope, event identity, byte count, cursor progression and completion. Stage oversized results in owner-private temporary storage, with cleanup on failure. The HTTP operation returns exact `text/plain; charset=utf-8` bytes. Plain and fancy CLI output write exactly those bytes without a banner or synthetic newline. Explicit manager JSON mode wraps the complete text in `body` with the handle and checksum. The manager publishes successful stdout only after complete verification. Shell redirection provides file export through the same command. Limits on individual provider pages do not truncate a successful full read.

Reading and replying preserve unread state. A full-page lookup inside the harness can set provider `retrieved` even while preparing a preview or private ACK. It cannot mark the message read or prove model presentation. Only correlated, complete native model-input evidence supports `presented`. Piped or redirected stdout, a count notice and a preview alone leave it unknown. Silent progress and the native reply link retain their original meanings. [Presentation evidence](../../../packages/houmao-cccc/src/houmao_cccc/presentation.py)

A sample preview payload contains the public message fields below. The handle stands for the live value returned by the selected gateway. A successful mutation can instead return only `{"status":"stored","handle":"HANDLE","operation_id":"OP"}`.

```json
{
  "handle": "HANDLE",
  "preview": "The fused kernel passed all five shapes. Median la",
  "preview_truncated": true,
  "body_md5": "80673236e318a3399ee5fc06c4ba024f"
}
```

### 5. Make Recovery Safe After a Lost Response

The manager allocates a fresh operation ID and records it durably before each initial managed send or reply, including the selected instance, caller and intended target. Raw HTTP clients supply a single `operation_id` inside the signed JSON body. The gateway records the operation, native parent, canonical request fingerprint and state under the caller and registration before provider I/O. Reuse the binding-scoped private trace store and provider deduplication where suitable. Fence concurrent requests, reject conflicting reuse, and make restart recovery operate on the original registration. Never deduplicate by body MD5 or literal text. [Trace store](../../../packages/houmao-cccc/src/houmao_cccc/trace.py) · [Signed request binding](../../../src/houmao/gateway/access_models.py)

An uncertain response returns the original operation ID and `houmao-mgr agents self operations reconcile OP`. That command resolves the caller’s recorded binding and calls `GET /v1/plugins/{instance}/chat/operations/{operation_id}`. Look up the durable result. If necessary, match read-only, Actor-authorized native evidence to the original Actor generation, operation kind, provider correlation and request fingerprint. Bound any history scan and report incomplete coverage. A missing row, response loss across a crash, or an unprovable match yields `unknown`; it cannot authorize a fresh send. Reconciliation never invokes the mutation, even with the same ID. A separately authorized deliberate redelivery is a different effect.

Manager JSON failures produce a nonzero exit, empty stdout, and one error object on stderr. The corresponding HTTP status uses the same error fields, including stable code, operation, recognized parameter/allowed values, dispatch outcome where applicable, and one safe next action. Preserve manager parser classification and deepest help path. For `--mode notify`, say that an ordinary send takes no mode and name `--request-reply`. For a managed `pull`, name `chat inbox`. Use `chat members` for an invalid recipient, authorized history for a stale handle, and the original operation for an unknown write. Public-safe suggestions may name declared options and enum values. Do not echo arbitrary submitted strings or disclose inaccessible resources.

Use a single machine-readable `error` object. For a known wrong send flag, the JSON fields include `code=unsupported_option`, `operation=chat.send`, `parameter=--mode`, `dispatch_outcome=not_sent`, `help_command` for the send leaf, and the specific correction. For a lost reply they instead identify `dispatch_outcome=unknown`, `recovery.action=reconcile` and the original operation ID. Only recognized public labels and enumerated choices can enter guidance. The equivalent HTTP response uses the wire parameter name.

### 6. Keep Notices Small and Test Discovery Separately

The notice renderer reads the canonical invocation descriptors. It emits the count, an inbox command, optional full-read guidance, silent mark-read guidance and a reply command. Pin the selected instance when required. Use `HANDLE` from the returned preview row. No bodies, previews, hashes, sender metadata, keys, or receipt strings enter the prompt. Keep the existing 1,024-byte or smaller host limit.

Add a discovery variant to the existing instructional bundle. Supply the team objective, introduction/acknowledgment request and manager entrypoint. Strip command recipes and pre-supplied Actor IDs from all agent-visible fixtures for that variant. Keep the four parallel Qwen 3.8 peers, advisory private workspaces, different research preferences, no assigned roles, and free team discussion. Keep the window as the measurement boundary and avoid an artificial per-peer or per-turn token cap. Complete the 12 directed introductions and 12 requested conversational acknowledgments before the 20-minute optimization clock. The tester observes and retains the Group. Record what help, notices, commands and outcomes each peer actually saw. Use deterministic negative cases to test one-correction recovery without coaching the live team. A marker starting at character 51 must appear only on explicit full retrieval. Score interface discovery, communication evidence and CUDA results independently.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A dead gateway silently falls open into barebone local execution | Persist immutable `gateway_mode` (`managed` vs. `bare`) in the session manifest at launch. For `managed`, fail closed on dead gateway (persisted artifacts only, require `relaunch`). Never select local-direct paths by probing gateway reachability. |
| Barebone email lacks credential or sandbox isolation | Document explicitly that `--no-gateway` runs email through the shared adapter under the calling process's own OS permissions. Require default gatewayed launch for sandboxed runtimes and credential-isolated online bindings. |
| Projection adds provider I/O, especially for old events | Warm scoped digests from authorized complete events, use bounded cache fills, and test cold starts, oversized content, page seams and outages. |
| A content-bearing preview upgrades a header-only grant | Require content authorization before projection and before serving cache hits. Keep public discovery and transport health secret-free. |
| CLI and gateway versions differ during rollout | Validate the declared contract at startup and use, give a typed incompatibility with exact version guidance, and keep help available offline. |
| Repeated evidence or a stale handle may target a replacement agent | Pin owner, logical binding, generation and event. Retain the original operation outcome through restart and reject a new registration. |

## Migration Plan

1. Land the immutable launch-time `gateway_mode` (`managed` default vs. `--no-gateway` barebone), dead-gateway fail-closed guard, operation contract in the core wheel, and matching declaration in the optional wheel. Exercise core-only and separate installed distributions before switching examples.
2. Cut over managed CLI, gateway routes, and passive-server gateway proxy together. Retire live `gateway attach`/`detach`, `tui_submission` fallback, detached passive direct-control routes, and displaced command names with non-executing migration diagnostics. Move existing typed requests, permissions, notifier rounds, packaging, docs, skills and test helpers to their canonical definitions.
3. Qualify the receiver, both gateway process modes, permanent launch-mode invariants (dead gateway = dead agent, barebone sender + email scope), scoped proof, and the discovery exercise. Historical immutable evidence and native CCCC wire contracts remain readable. Coordinate the already integrated inbox predecessor before archiving so its older CLI grammar cannot overwrite the archived handle contract.
4. For rollback, restore a matched core/plugin release and matching instructions at a stopped-agent boundary. Preserve CCCC data and private operation/trace records. Surface unresolved writes for reconciliation before accepting another attempt.
