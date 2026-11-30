# Proposal

## Why

Peers in the Qwen and Hermes runs had to recover from a guessed send mode, an unread filter, and a mix-up between a gateway base URL and a plugin URL. At the same time, the boundary between `houmao-mgr`, optional plugin CLIs, and `agent-gateway` has blurred because agents can attach or detach gateways mid-life and fall back across local-direct, passive-detached, and TUI-submission execution paths. Agents need one clear component boundary, one discoverable operation per intent, a correction at the point of failure, and control over how much message text enters their context. [CCCC run](../../../.imsight-arts/project-mgr/agent-driven-testing/reports/20261125T062600Z-agent-cccc.md) · [Hermes run](../../../.imsight-arts/project-mgr/agent-driven-testing/reports/20261127T041800Z-agent-hermes.md)

## What Changes

- **BREAKING** Establish a permanent launch-time agent mode and clear boundary between `houmao-mgr`, `agent-gateway`, and optional plugin CLIs. Managed launches default to a gatewayed agent (`gateway_mode: managed`) where the gateway is a permanent part of the agent: the underlying brain may restart behind a live gateway, gateway death means agent death (only persisted artifacts remain inspectable, zero silent fallback, restart required), and live `gateway attach` / `gateway detach` are retired. Explicitly requesting `--no-gateway` launches a permanently barebone agent (`gateway_mode: bare`) with no authorization enforcement, no credential or sandbox isolation, no queues/loops/daemons, and no CCCC; `houmao-mgr` serves barebone agents strictly as a one-off client surface (outbound sender to gatewayed or bare targets, plus one-off email polling and sending through the shared mailbox adapter). Remove `tui_submission` (`authoritative: false`) mail fallback, dead-gateway local fallback, and detached passive-server control bypasses.
- **BREAKING** Make `houmao-mgr` the managed-agent entrypoint. Team chat uses the sender’s gateway and CCCC Actor recipients. Peer work and privileged turn control use an explicitly selected Houmao agent. Ordinary email names its channel. The optional CCCC distribution contributes managed commands and retains its separate explicit provider-direct client.
- Define each managed operation once. Render offline help, permission-aware live capabilities, gateway operation descriptions, short notice guides, and safe next actions from the same definitions. Reuse the gateway’s existing authorization rules.
- **BREAKING** Give managed chat one handle vocabulary and one resource tree. Lists and individual previews return up to 50 Unicode code points plus the MD5 of the complete original UTF-8 body. Status operations return status. Only explicit `chat get-body HANDLE` and its HTTP operation return the full text. The CLI supports exact stdout and shell redirection.
- Keep signatures and connection tokens inside the harness. Generate and retain an operation ID before each new managed send or reply. Expose a read-only way to reconcile an uncertain write. Silent read and processing markers, native replies, and per-recipient progress keep their separate meanings.
- Migrate first-party callers, packaged instructions, docs and fixtures together. Qualify context bounds, one-step error recovery, permanent gateway-mode boundaries, and a four-peer Qwen discovery exercise alongside the existing communication and CUDA checks.

## Capabilities

### New Capabilities

- `managed-agent-operation-discovery` owns the shared operation definitions, Host Control Plane versus Gateway Runtime versus Barebone Client placement rules, offline versus live discovery, audience and target selection, and discoverability qualification.

### Modified Capabilities

- `cccc-chat` owns the managed command and URL map, return projections, identity, retry evidence, silent markers and direct-client boundary.
- `cccc-deferred-mail` distinguishes explicit ordered CCCC Mail consumption from team chat and ordinary email.
- `gateway-plugin-api` connects optional command descriptions to the installed plugin’s authorized routes and generates bounded notices.
- `agent-gateway`, `brain-launch-runtime`, `houmao-mgr-project-easy-cli`, `passive-server-gateway-proxy`, `passive-server-request-submission`, and `authenticated-gateway-access` own permanent launch-time `gateway_mode` (gatewayed default vs. explicit `--no-gateway` barebone), dead-gateway = dead-agent fail-closed semantics, typed gateway effects, verified forwarding, and operation-specific admission.
- `houmao-mgr-agents-scope-cli` and `houmao-srv-ctrl-native-cli` own command targeting, renamed commands, retirement of live `gateway attach`/`detach` and `tui_submission` fallback, barebone one-off routing, and the cutover for managed clients.
- `houmao-mgr-error-diagnostics` and `houmao-mgr-print-style` own actionable human and machine feedback (including dead-gateway, barebone-unsupported, and retired attach/detach diagnostics) and exact content output.
- `houmao-agent-entrypoint-skill`, `houmao-agent-messaging-skill`, `houmao-agent-gateway-skill`, `houmao-manage-agent-instance-skill`, and `houmao-agent-access-skill` teach gateway-by-default launch, explicit barebone posture, identity, capabilities, target selection, and the canonical operations.
- `houmao-agent-email-comms-skill`, `agent-mailbox-system-skills`, `houmao-adv-usage-pattern-skill`, `houmao-operator-messaging-skill`, and `docs-cli-reference` align email rounds, barebone email limits, agent patterns, operator handoffs, and the CLI reference with the same command and lifecycle contract.

## Impact

The change spans the core manager and gateway, public plugin SDK, optional CCCC wheel, passive adapters, and agent instructions. It uses the qualified receiver and stock CCCC operations. Native CCCC, its Web interface, and its receiver patches require zero edits. The current branch already contains the archived handle/signing contract and the implemented inbox notice behavior. Use that combined baseline when integrating these deltas. [Handle and signing change](../archive/2026-11-30-simplify-cccc-message-handles-and-signing/proposal.md) · [Inbox notice predecessor](../replace-cccc-chat-prompts-with-inbox-notices/proposal.md)
