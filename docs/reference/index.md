# Runtime Reference

## CLI Surfaces

- [houmao-mgr](cli/houmao-mgr.md): Primary management CLI for agents, brains, projects, credentials, mailbox, and local workflow control.
- [system-skills](cli/system-skills.md): Install released skills from the tagged public repository, or install, inspect, upgrade, and remove config-owned admin or agent packs with Houmao's manager.
- [houmao-passive-server](cli/houmao-passive-server.md): Maintained registry-driven API server for discovery, observation, request submission, gateway proxying, mail proxying, and managed-headless agents.
- [CLI Entrypoints](cli.md): Module-level entry points and common runtime flags.

### Managed-Agent Command Families

- [scoped agents gateway](cli/agents-gateway.md): Gateway lifecycle and explicit live-gateway request commands.
- [scoped agents turn](cli/agents-turn.md): Managed headless turn submission and inspection.
- [scoped agents mail](cli/agents-mail.md): Managed-agent mailbox follow-up commands.
- [scoped agents mailbox](cli/agents-mailbox.md): Late filesystem mailbox registration for local managed agents.
- [admin cleanup](cli/admin-cleanup.md): Registry and runtime maintenance commands.

## Build Phase

- [Launch Overrides](build-phase/launch-overrides.md): Override system for launch parameters.
- [Launch Policy](build-phase/launch-policy.md): Policy engine for operator prompt modes and unattended execution.

## Run Phase

- [Launch Plan](run-phase/launch-plan.md): Composing manifest + role into a backend-specific plan.
- [Session Lifecycle](run-phase/session-lifecycle.md): Start, resume, prompt, and stop sessions.
- [Backends](run-phase/backends.md): Backend model and per-backend notes.
- [Native Home and Common-Plugin Refresh](run-phase/native-refresh.md): External update, passive freshness checks, native automatic updates, refresh effects, and the separate `restart`/`rebuild` boundary.
- [Native Refresh Compatibility](run-phase/native-refresh-compatibility.md): Best-effort Kimi Code, Codex, and Claude Code evidence, managed transport limits, and common-plugin freshness coverage.
- [Native Refresh Acceptance](run-phase/native-refresh-acceptance.md): Scenario-level evidence for all 112 native-home/common-refresh, CLI, DSH headless, and passive-proxy delta scenarios.
- [DSH Headless](run-phase/dsh-headless.md) covers the one-shot CLI, exact continuation, and durable turn output.
- [DSH ACP Service](run-phase/dsh-service.md) covers the persistent owner, request admission, and lifecycle.
- [Kimi Code ACP Service](run-phase/kimi-acp-service.md) covers persistent stdio control, permissions, and exact continuation.
- [Kimi Web](run-phase/kimi-web.md) covers browser access, readiness checks, and shared native conversation control.
- [Codex App-Server Service](run-phase/codex-app-server-service.md) covers private stdio, native turn status, and exact thread resume.
- [DSH Headless Integrations](run-phase/dsh-headless-integrations.md): Gateway, passive-server, mailbox, and owner-bound plugin behavior.
- [DSH Headless Acceptance](run-phase/dsh-headless-acceptance.md): Scenario evidence and remaining qualification gates.
- [DSH Web Compatibility](run-phase/dsh-web.md): Browser entry, shared-session authority, admission, and lifecycle boundaries.
- [DSH Web Native Control](run-phase/dsh-web-control.md): Authorized API peers, final native admission, receipts, and explicit recovery.
- [DSH Web Integrations](run-phase/dsh-web-integrations.md): Gateway/plugin delivery, shared native observation, and passive-server behavior.
- [DSH Web Acceptance](run-phase/dsh-web-acceptance.md): Interactive delta scenarios and their qualification status.
- [Role Injection](run-phase/role-injection.md): Per-backend role injection strategies.
- [Managed Launch Prompt Header](run-phase/managed-prompt-header.md): Houmao-owned prompt header prepended to every managed launch by default — content, composition order, opt-out flags, and stored launch-profile policy.

## Subsystems

- [Gateway](gateway/index.md): Per-agent FastAPI sidecar for session control and mail.
- [Notifier-Prompt-Driven Loop Runtime](gateway/operations/notifier-prompt-driven-loops.md): Mail-driven loop model where notifier prompts wake agents, event skills process mail, tick skills run once from prompt turns, and agents must not wait in-chat.
- [Mailbox](mailbox/index.md): Unified mailbox protocol — filesystem and Stalwart JMAP.
- [TUI Tracking State Model](tui-tracking/state-model.md): Tracked state, signals, and transitions.
- [TUI Tracking Detectors](tui-tracking/detectors.md): Detector profiles and registry.
- [TUI Tracking Replay](tui-tracking/replay.md): State reducer and replay engine.
- [Completion Detection](lifecycle/completion-detection.md): Turn-anchored readiness and completion pipelines.
- [Agent Registry](registry/index.md): Session discovery and managed agent records.
- [Terminal Record](terminal-record/index.md): tmux session recording and replay.
- [System Files](system-files/index.md): Filesystem layout and owned paths.

## Other Reference

- [Claude Vendor Login Files](claude-vendor-login-files.md): How Houmao imports `.credentials.json` and `.claude.json`, and how to validate that lane locally.
- [Release Publishing](release-publishing.md): PyPI trusted publishing setup and the GitHub release flow.
- [Realm Controller](realm_controller.md): Runtime session orchestration.
- [Passive Server API](cli/houmao-passive-server.md): Maintained API-based coordination for running agents.
- [Managed-Agent API](managed_agent_api.md): Direct agent control API surface.

- [Realm Controller Send-Keys](realm_controller_send_keys.md): Raw tmux send-keys control.
- [Houmao Server Pair](houmao_server_pair.md): Historical old-server pair notes for recognizing retired workflows.
- [Houmao Server Agent API Live Suite](houmao_server_agent_api_live_suite.md): Historical old-server API validation notes.

## Developer Guides

- [TUI Parsing](../developer/tui-parsing/index.md): Shadow parser architecture and maintenance.
- [Terminal Recorder](../developer/terminal-record/index.md): Recording internals.
- [Retired Server Internals](../developer/houmao-server/index.md): Internal notes for retained old-server modules.
