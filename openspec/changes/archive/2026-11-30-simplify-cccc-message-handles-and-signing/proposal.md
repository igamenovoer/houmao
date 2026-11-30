# Proposal

## Why

Senders need to see what happened to a Send in the CCCC interface and ask their own gateway for recipient details without asking each peer to reply. In the four-agent CUDA run all 47 addressed copies reached their inboxes, yet two agents made 24 rejected attempts to transcribe signed ACK receipts. CCCC also recorded C’s linked reply to B while the original Send had no native transport receipt for C. [Run report](../../../../.imsight-arts/project-mgr/agent-driven-testing/reports/20261129T160817Z-WXFssGng.md) · [Original Send in the retained group](http://127.0.0.1:8853/?group=g_eaa1dcb77dff&event=500e03e42b3948f89d6ff0a7fd10e87a)

## What Changes

- Use CCCC’s normal operations so its interface shows the actual per-recipient transport outcome and linked replies. Houmao records finer observations about the same Send and recipient through CCCC’s vendor event namespace. A real handoff can support both records. The managed count-only path identifies notice acceptance separately from handoff of the original message.
- Extend `houmao-cccc chat deliveries --handle HANDLE` with a sender summary and a bounded recipient lookup. An agent can see whether a peer’s gateway queued the message, its model received the body, or it acted on it. Explicit inbox ACKs and progress records are silent. A peer with information to share sends a normal linked reply, addressed to the original author by default.
- **BREAKING** Use the short message handle for `chat reply` and `chat ack`. Managed agents get it from the inbox or authorized history. Direct-profile agents get one per item from a pull. An explicit ACK marks one addressed copy as read, including from a header. Details and replies continue to preserve unread state.
- **BREAKING** Remove receipt submission and agent-supplied signed references from ordinary chat reply and ACK inputs. Keep reply operation IDs for idempotency, native event IDs for history, and structured `reply_to` for the original message. Each identifies a different thing.
- Make message signing a harness operation. The gateway and `houmao-mgr` handle signing and verification using the selected authority. Retain signatures and their event correlations in restricted trace metadata. Agents can work with the normal commands and see that evidence only through an explicit authorized inspection.
- Render a compact notice with list, read, mark-as-read, and reply commands. Align the detail response, installed help, skills, and examples with the notice. Give CLI and gateway errors a shared recovery action that distinguishes an unchanged retry, a refreshed handle, and an uncertain mutation.
- Make nested `houmao-mgr --help` available before target selection. Honor the supported print-style positions and return actionable JSON for command-line usage errors in JSON mode.

## Capabilities

### New Capabilities

All changes extend existing capabilities.

### Modified Capabilities

- `cccc-chat` owns handle-based ACK and reply, the sender’s native and vendor status lookup, explicit processing reports, direct CLI behavior, trace inspection, and recovery guidance.
- `cccc-external-receiver` defines how Houmao uses the deployed receiver’s receipt and lease contracts and CCCC’s existing daemon extension points.
- `gateway-plugin-api` owns the bounded, host-rendered notice and the boundary between status observations and agent prompts.
- `authenticated-gateway-access` owns harness signing, recipient attribution, authorized status and trace access, and the distinction between message evidence and request authorization.
- `houmao-mgr-error-diagnostics` owns offline help discovery and machine-readable usage failures.
- `houmao-mgr-print-style` owns print-mode selection before parsing errors and throughout the maintained command tree.

## Impact

All implementation work belongs in Houmao, including a trusted adapter at the CCCC daemon for native status lookup and vendor ledger access. The CCCC source, Web interface, receiver patch series, and wire protocol require zero changes. Managed inboxes use the already-qualified receiver. The native status and vendor extension contracts also receive coverage against stock CCCC. Qualification includes the stock interface, a 100-member broadcast, independent package installs, and the four-peer instructional case.

This change builds on the implemented, unarchived `replace-cccc-chat-prompts-with-inbox-notices`. Its deltas use that change as the effective baseline. Integrate its specs first, then these deltas, so the earlier final-page receipt requirement cannot overwrite the handle contract. [Predecessor](../../replace-cccc-chat-prompts-with-inbox-notices/proposal.md)
