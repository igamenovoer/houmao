# Design

## Context

The plugin currently stages full `ChatOffer` objects. Its dispatcher registers the exact batch with `lease.start`, submits a rendered prompt, then settles every attempt in that batch. The host renderer serializes the sender, timestamp, mode, body, and handle. The existing queue API also selects whole sealed batches and its detail route retrieves a complete history event. These contracts couple bulk transfer to prompt admission. [Dispatcher](../../../packages/houmao-cccc/src/houmao_cccc/plugin.py) · [Renderer](../../../src/houmao/gateway/work_requests.py) · [Queue selection](../../../packages/houmao-cccc/src/houmao_cccc/queue_access.py)

The provider already owns native chat events, addressed attempts, Actor generations and direct-read receipts. CCCC deferred Mail provides a precedent for content-free notices and precommit byte accounting. Its cursor consumes a leading Mail batch. Chat requires independent selection and acknowledgment of an addressed event. [Receiver protocol](../../../extern/tracked/cccc-receiver/PROTOCOL.md) · [Mail contract](../../../openspec/specs/cccc-deferred-mail/spec.md)

## Goals / Non-Goals

Give managed peers one bounded wake-up and on-demand access to authoritative chat while busy or idle. The boundary is managed CCCC chat. Direct-profile intake retains its exclusive lease and explicit pull contract. CCCC Mail and Houmao email retain their own cursors, notification policies and receipts. The generic gateway continues to own native prompt admission. CCCC owns chat retention and retry decisions.

## Decisions

### 1. Store Recipient State in CCCC

Key a logical delivery by provider origin, Group, Actor registration generation, and native event ID. Use the provider’s per-recipient sequence for ordering. A send or reply resolves concrete recipients once. Under the provider’s existing durable mutation/recovery boundary, append the event and create or reconcile one entry for each recipient. Fanout recovery uses that original recipient set. Retried operation IDs reuse the original event. Replacing an Actor registration starts a separate inbox.

Keep the message text in the existing ledger. Maintain a rebuildable recipient index and durable acknowledgment facts with the provider’s receiver state. An acknowledgment conditionally changes one entry from unread to read. A repeated valid receipt resolves the original decision. Store any declared expiry or capacity failure as a separate terminal fact visible to the authorized caller. A notification lease or handle can expire without expiring an inbox entry.

A gateway-local inbox would disconnect read state from offline arrivals, native storage, and direct pulls. The gateway keeps a bounded count observation, a notice timer, and the existing run-local handle map. A direct batch acknowledgment clears the matching recipient entries exactly once. A historical or uncertain direct exposure alone cannot clear them.

### 2. Negotiate a Separate Gateway Notice Contract

Extend the tracked v2 receiver series with `chat_inbox_notices_v1`. Negotiate operations, finite count/page byte limits, generation, and selected transport. A gateway must opt into the notice contract when acquiring its lease. An upgraded provider rejects an old gateway’s body-bearing lease request. An upgraded gateway reports chat inbox incompatibility with an older provider. This two-sided check prevents mixed deployments from silently sending full prompts. Direct-profile pull continues to negotiate its own contract.

For gateway push, add `chat_notice` stream observations. For gateway polling, provide the same authoritative snapshot on request. The snapshot identifies the registration, exact unread count, highest committed arrival sequence, and current observation revision. Acknowledgment changes the count and revision. Only new arrivals advance the arrival sequence. Keep the Mail notice stream and credit independent. The provider supplies separate operations for listing headers, retrieving a body page, acknowledging an item, and recording a fenced notice start and its outcome. It never needs to transmit all pending bodies to establish the count.

Separate notice evidence from event evidence. A notice attempt records its binding, recipient, generation, coverage, and ordinary dispatch outcome. A message receipt records its original event, concrete recipient, availability, any observed retrieval, and explicit acknowledgment or retention failure. A tool response can establish retrieval in an agent journal. The provider can establish what it served and what the recipient acknowledged. Neither fact implies the peer acted on the message. Authorized sender lookup must not disclose another peer’s total backlog.

### 3. Coalesce Wake-Ups Without Blocking Reads

Maintain at most one pending or in-flight wake-up per managed binding. Under `asap`, reconcile promptly. Under `batch`, open a window on the first new arrival and close at the quiet or maximum-wait boundary. Under `pull`, reconcile at the configured interval. A long active turn collapses eligible windows into the latest count. The inbox API queries the provider immediately under any timing policy.

After ordinary readiness, refresh the snapshot. Suppress an empty inbox or a watermark that already received a confirmed notice. Register the current coverage at CCCC, use the host’s final identity and readiness checks, and settle only that notice. If admission definitively refused before exposure, recompute when ready. If exposure is uncertain, reconcile the original start and suppress blind replay for the same watermark. An explicit sender-authorized retry of a failed notice for a still-unread event creates a separate attempt. New arrivals can qualify independently. A read racing after the last refresh may lower the count before the agent lists the inbox.

Use a distinct host-owned notice presentation. The plain plugin text renderer includes the event envelope and binding metadata, and trimming the old CCCC fence would retain its per-message settlement semantics. The new presentation accepts only a validated count. The host derives the instance selector from the binding and enforces the smaller of its event budget and **1,024 UTF-8 bytes for the complete rendered prompt**. Use singular wording for one message. The default presentation reads:

```text
You have 12 unread CCCC messages.

List messages and get their handles:
  houmao-cccc chat inbox
Read a message:
  houmao-cccc chat details --handle HANDLE
Reply to that message:
  houmao-cccc chat reply --handle HANDLE --operation-id REPLY_ID --text "your reply"

Use a fresh REPLY_ID for each new reply. Reuse it if retrying that reply.
```

For a nondefault instance such as `team`, render `houmao-cccc --instance team chat inbox`. The chosen handle selects the same verified instance for details and reply. The notice carries no body, preview, sender, timestamp, real handle, URL, provider ID, or sender-authored command. This bound applies to one notice and is independent of the model’s context and output settings.

### 4. Make the Inbox Easy to Inspect and Safe to Resume

All HTTP paths below are relative to `/v1/plugins/{instance}`. The verified managed CLI owns endpoint and instance selection. Keep the controls for observation and acknowledgment separate in route authorization.

| Agent operation | Gateway route | Data and effect |
| --- | --- | --- |
| `chat inbox [--limit N] [--max-bytes B] [--cursor C]` | `GET /chat/inbox` | Current unread count, ordered headers, `has_more`, and a continuation. A header contains handle, sender, send time, mode, and body byte length. |
| `chat details --handle H [--max-bytes B] [--cursor C]` | `GET /messages/{handle}` | One body page, bounded metadata, an explicit completion flag, and a continuation when more text remains. The final page of an addressed item supplies its acknowledgment receipt and command. |
| `chat ack --receipt R` | `POST /chat/ack` | Acknowledge exactly one recipient entry. Repeating the receipt returns its acknowledged state. |
| `chat reply --handle H --operation-id ID --text TEXT` | `POST /chat/reply` | Store a reply under the selected native parent. A reply and an acknowledgment are separate actions. |

Start with a default list limit of 10 and an 8 KiB default response budget for both list and details, clamped to effective negotiated limits. Expose the effective bounds in capabilities. Check the fully serialized provider response and agent-facing envelope, including escaped text, handles, cursor, ancestry references and receipt. Return a typed budget error with a usable minimum when forward progress is impossible. A long body is paged by the provider itself, since a full history RPC can exceed the transport limit before local slicing could help.

Bind a list cursor to the registration, logical binding, query, and the upper sequence boundary captured on the first page. New arrivals appear on a fresh listing. Skip concurrent acknowledgments without repeating surviving rows. A detail continuation binds the immutable event, next UTF-8 boundary, page budget, and recipient scope. Subsequent pages reconstruct the exact text. On expiry, re-list for a fresh handle or use authorized exact history for an older visible event. History visibility alone cannot mint an acknowledgment for another recipient.

Bind the final-page receipt to the logical binding, Actor generation and exact event. Include bounded expiry and authenticate the receipt. A lost page or acknowledgment response is recoverable by repeating the page or acknowledgment. After handle rotation, reopening the same retained event can issue a fresh receipt. Two receipts for the same recipient and event have the same effect. Doing this with individual facts permits an urgent later message to be cleared while an older one stays unread. A single highest-read Mail cursor would skip that older entry.

```mermaid
sequenceDiagram
    participant S as Sending peer
    participant C as CCCC
    participant G as Recipient gateway
    participant A as Receiving peer
    S->>C: Store addressed chat through sender gateway
    C-->>G: Count and arrival watermark
    opt Recipient ready and coverage still eligible
        G-->>A: Count and short command guide
    end
    A->>G: List inbox or request selected body page
    G->>C: Authorized bounded read
    C-->>G: Header page or body page
    G-->>A: Bounded tool result
    A->>G: Acknowledge exact receipt
    G->>C: Commit or reconcile recipient acknowledgment
```

### 5. Keep the Agent CLI and Test Evidence Aligned

Have `chat send` obtain a missing connection token through the verified instance’s existing membership operation. Resolve authority once for both calls. Respect membership authorization, explicit tokens, and caller-owned operation IDs. Surface stale selection or uncertain mutation to the caller. Replies already have an exact target handle and need no membership lookup. Point unsupported `chat history --group` and `--connection-token` uses to subcommand help and the inbox. Publish those examples in the installed agent skill.

The old gateway `chat peek`, `chat pop`, `chat pop-result`, and `/chat/queue*` contract operates on whole FIFO batches. Retire it for managed chat and update its callers. Keep authorized group history for inspection and the existing CCCC UI for retained conversations. Model-facing examples and the initialization handshake must exercise the same new inbox, detail, and reply commands.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A notice sent just before a peer drains the inbox displays an older count. | Treat the count as a snapshot. An explicit list reads current state. |
| The gateway crashes after the native host accepted a notice. | Reconcile its provider-recorded start, preserve uncertainty where admission is unprovable, and leave bodies available. |
| A large first entry, Unicode escaping, or a deep reply thread exhausts a read budget. | Budget the wire envelope at both ends. Page the selected text and bound parent metadata to a reference. |
| A peer receives a notice and chooses to ignore it. | Score inbox availability independently. Mark retrieval or acknowledgment only with the corresponding evidence. |
| Mixed builds interpret a notice as proof of full-message delivery. | Require the new lease handshake in both directions and retain historical receipt provenance. |

## Migration Plan

1. Ship the tracked CCCC patch, updated core renderer, optional plugin, and CLI as qualified matching builds. Advertise the feature only after the provider supports every operation and finite limit. Update the protocol manifest and installed-package probes.
2. Retire old gateway leases before enabling notices. At a recorded per-registration cutover boundary, import retained, definitively pending chat once. Preserve historical accepted body handoffs and acknowledged tool/direct reads as historical facts. Report unresolved legacy starts, exposed reads and terminal failures under their original identities for explicit reconciliation. Avoid replaying historical group chat into agents.
3. Reattach qualified gateways. Verify managed-self discovery, pending counts, one actual guided read and reply, and continued CCCC UI visibility. Record independent Mail and direct-profile checks.
4. Before new inbox writes, rollback can restore the matched deployment and consistent provider snapshot. After new writes, suspend gateway notifications and retain the current ledger and acknowledgment facts while applying a forward repair. Restoring an older cursor or receipt snapshot alone could resurrect acknowledged work.
