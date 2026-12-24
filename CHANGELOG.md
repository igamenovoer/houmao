# Changelog

This changelog tracks published Houmao releases.

The entries below summarize user-visible changes from the tagged release history rather than listing every commit verbatim.

## [3.3.2] - 2026-12-24

### Fixed

- **Managed agent recovery after tmux loss.** After a session disappears or the owner confirms that a Houmao-managed server exited, `stop` and `restart` can shut down the verified gateway and provider. Restart preserves the agent ID, home, memory, and socket. A clean rollback leaves the stopped agent ready for a later `start`. [Issue #110](https://github.com/igamenovoer/houmao/issues/110)
- **Web removal on a fresh registry.** Removing a stopped agent retires its record even after the session manifest is gone. With `--purge`, removal deletes the record. A matching retry can finish an interrupted registry update while protecting a replacement agent.
- **Kimi Web startup.** The supervisor uses `KIMI_CODE_HOME` independently of `DSH_HOME` and reports home preparation errors without exposing credentials.

### Changed

- **Shell scripts.** Selected-agent `start`, `stop`, and `restart` now exit 1 when the action returns `success: false`. JSON output still contains one result with the failure detail.
- **Existing sessions.** Stop active agents with the version that launched them before upgrading. Older records can lack the process identity needed to verify shutdown. Houmao blocks recovery if it cannot establish ownership or confirm server exit.

### Installation

```bash
uv tool install 'houmao==3.3.2'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.3.2
```

[Compare v3.3.1 and v3.3.2](https://github.com/igamenovoer/houmao/compare/v3.3.1...v3.3.2)

## [3.3.1] - 2026-12-24

### Fixed

- **Single-wheel packaging for `houmao-cccc` and `houmao-cccc-gateway`.** Moved `houmao_cccc` from the retired `packages/houmao-cccc/` distribution into `src/houmao_cccc/` inside the core `Houmao` wheel and source distribution. Running `uv tool install houmao` now installs all four executables (`houmao-mgr`, `houmao-passive-server`, `houmao-cccc`, `houmao-cccc-gateway`) alongside the `cccc` gateway plugin (`houmao.gateway_plugins`) and managed command (`houmao.managed_commands`) entry points in one environment without a second wheel or additional third-party dependencies. [CCCC Gateway Integration](https://igamenovoer.github.io/houmao/reference/gateway/cccc/) · [Gateway Plugins](https://igamenovoer.github.io/houmao/reference/gateway/plugins/)

### Changed

- **Preserved one-way plugin isolation and passive-until-configured startup.** Kept `src/houmao/` free of direct `houmao_cccc` imports and restricted `src/houmao_cccc/` to public `houmao.gateway` interfaces, backed by AST boundary unit tests. Unconfigured gateways still skip importing `houmao_cccc` and open no CCCC connection, while independent third-party plugin wheels remain supported. Consolidated unique CCCC operator reference material (profile JSON schema, client key generation, credential import, and per-client-type grant catalog) into `docs/reference/gateway/cccc.md` and updated CCCC qualification scripts, integration tests, docs, and active public system skills for single-wheel installation.
- **Upgrade note for environments with a prior standalone `houmao-cccc` wheel.** If an environment still has an older standalone `houmao-cccc` distribution installed alongside `Houmao 3.3.1`, plugin discovery rejects the duplicate `cccc` entry point with `implementation_ambiguous`. Remove the retired standalone wheel (`pip uninstall houmao-cccc` or `uv tool install --reinstall houmao`) during upgrade.

### Installation

```bash
uv tool install 'houmao==3.3.1'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.3.1
```

[Compare v3.3.0 and v3.3.1](https://github.com/igamenovoer/houmao/compare/v3.3.0...v3.3.1)

## [3.3.0] - 2026-12-23

### Added

- **Non-starting agent home preparation and in-place stopped-home rebuild.** `houmao-mgr project agents create` materializes a managed home, memory seed, optional Agent Definition workspace, session manifest (`has_started = false`, `native_surface = null`), and non-live gateway `desired-config.json` in `stopped` (`stop_reason = "created"`) state without starting tmux, provider, or gateway processes. `houmao-mgr project agents rebuild --agent-id <id>` re-projects Houmao-managed prompt, skill, auth, and config files onto a compatible `stopped` home in place (`stop_reason = "rebuilt"`) while preserving `agent_id`, provider-local history, managed memory (`houmao-memo.md` and `pages/`), and session/gateway continuity. Both commands support `--executor` delegation and `ExecutorAgentLocatorV1` publication. [Session Lifecycle](https://igamenovoer.github.io/houmao/reference/run-phase/session-lifecycle/) · [Manager CLI](https://igamenovoer.github.io/houmao/reference/cli/houmao-mgr/)
- **Shared `houmao-cccc-gateway` service on stock CCCC native Unix IPC v1 with live HTTP administration (optional `houmao-cccc` package).** Replaced the legacy five-patch CCCC receiver series and direct/progress tooling with the standalone authenticated `houmao-cccc-gateway` service mediating stock upstream CCCC daemons for both managed agent plugins and standalone `houmao-cccc --profile NAME` clients, including cross-user and remote HTTPS deployments. Added private SQLite durable access and coordination storage, startup configuration snapshots (`service.json`), optional startup administrator seeding (`--admin-key` or YAML `admin_keys`), and live revisioned administration under `/v1/cccc/admin` for admin keys, passive Actor bindings, and client enrollments, grant updates, key rotation, and revocation. [CCCC Gateway Integration](https://igamenovoer.github.io/houmao/reference/gateway/cccc/) · [CCCC Package Guide](https://github.com/igamenovoer/houmao/blob/v3.3.0/packages/houmao-cccc/README.md)

### Changed

- **Breaking: simplified managed-agent lifecycle verbs and 3-state registry.** Split home-lifecycle verbs under `houmao-mgr project agents` (`create`, fresh-birth-only `launch`, and `rebuild`) from process-lifecycle verbs under `houmao-mgr agents single` (`start`, `stop`, `restart`, `remove [--dry-run] [--force] [--purge]`) and `houmao-mgr agents self restart`. Initial `agents single ... start` of a never-started `create`d agent defaults to a fresh chat (`new`) rather than firing a launch profile's stored restart chat-session policy unless `--chat-session-mode` is passed explicitly. Reduced persisted `LifecycleState` to `active`, `stopped`, and `retired`, removing unused `relaunching`. Retired `agents single/self relaunch`, `project agents launch --reuse-home`, `project agents launch --force [keep-stale|clean]`, and `agents single ... cleanup session` (retaining `cleanup logs|mailbox`) with explicit migration errors, and updated packaged public system skills, built-in manuals, and reference docs. [Session Lifecycle](https://igamenovoer.github.io/houmao/reference/run-phase/session-lifecycle/) · [Launch Profiles](https://igamenovoer.github.io/houmao/getting-started/launch-profiles/) · [Degraded and Stale Recovery](https://igamenovoer.github.io/houmao/reference/run-phase/degraded-stale-recovery/)

### Fixed

- **Kimi Code `2.10.1` workspace-key, workspace-trust, and TUI modal compatibility.** Updated Kimi workspace-trust pre-seeding, ACP session journal lookup, and hook-observation wire journal lookup to resolve `cwd`, the enclosing Git repository or worktree root, and the main repository root for linked Git worktrees while preserving strict `O_NOFOLLOW` and exact `state.json["cwd"] == workspace` checks. Updated the Kimi TUI signal detector to recognize `"Trust this project?"` alongside `"Trust this folder?"` and broadened rendered-chrome markers for third-party models. [Kimi ACP Service](https://igamenovoer.github.io/houmao/reference/run-phase/kimi-acp-service/) · [TUI Detectors](https://igamenovoer.github.io/houmao/reference/tui-tracking/detectors/)

### Installation

```bash
uv tool install 'houmao==3.3.0'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.3.0
```

[Compare v3.2.4 and v3.3.0](https://github.com/igamenovoer/houmao/compare/v3.2.4...v3.3.0)

## [3.2.4] - 2026-12-06

### Changed

- **Structured app-server backend is now the default for Codex TUI (`codex_app_server_tui`).** Managed Codex `tui` sessions now run a detached owner-private `codex app-server --listen unix://` connected over WebSocket-on-UDS (`ws://localhost/rpc`) while launching the stock Codex TUI in tmux window 0 via `codex resume <thread_id> --remote unix://`. Prompt submission, interruption, live turn activity, usage attribution (`codex-native-turn.json`), and human-TUI coexistence now use exact JSON-RPC (`evidence_source="tui_native"`, `correlation="native_turn"`) instead of screen scraping, with independent `terminal_attachment` tracking (`attached`, `detached`, or `unverified`), `as_is` human-resolvable approval tracking (`approval_pending` cleared on `serverRequest/resolved`), exact `continue` and `fresh` relaunch, and dual teardown on explicit `stop`. Gateway, passive server, manager CLI, and AG-UI (`native_tui`) project `codex_app_server_tui` alongside `hermes_tui` and reject parser-only `/v1/tui/*`, `send_keys`, and parser timing override operations. [Codex App-Server Service and TUI](https://igamenovoer.github.io/houmao/reference/run-phase/codex-app-server-service/) · [Backends](https://igamenovoer.github.io/houmao/reference/run-phase/backends/) · [Managed Agent API](https://igamenovoer.github.io/houmao/reference/managed_agent_api/)
- **Breaking: minimum Codex version raised to `>=0.170.0` across all live Codex backends.** All live Codex launch strategies (`codex_app_server_tui`, `codex_app_server`, `codex_headless`, and env-gated legacy `local_interactive`) and the app-server handshake now require Codex `>=0.170.0`, failing preflight cleanly for older or unparseable builds. Unattended `codex_app_server_tui` launches pre-seed private `CODEX_HOME/config.toml` workspace trust and notice suppression for modal-free TUI startup while passing permissions and `developerInstructions` through native thread parameters. [Session Lifecycle](https://igamenovoer.github.io/houmao/reference/run-phase/session-lifecycle/) · [Manager CLI](https://igamenovoer.github.io/houmao/reference/cli/houmao-mgr/)
- **Breaking: legacy Codex TUI state tracking retired from ordinary UX.** Screen-scraped Codex `local_interactive` / `codex_tui` tracking is deprecated and planned for retirement. Ordinary Codex `tui` launches and explicit `local_interactive` requests or relaunches reject legacy tracking unless `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` (`1`, `true`, `yes`, or `on`) is set, emitting explicit retirement warnings whenever forced. Pre-existing persisted legacy Codex `local_interactive` agents remain inspectable (`state`, `project agents get`) and stoppable (`stop`) without setting the environment variable while emitting retirement warnings, and the frozen `0.162.1` `codex_tui` detector remains available in `shared_tui_tracking` for historical recording replay with `DeprecationWarning` and structured warning logs. [TUI Detectors](https://igamenovoer.github.io/houmao/reference/tui-tracking/detectors/)

### Installation

```bash
uv tool install 'houmao==3.2.4'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.2.4
```

[Compare v3.2.3 and v3.2.4](https://github.com/igamenovoer/houmao/compare/v3.2.3...v3.2.4)

## [3.2.3] - 2026-12-04

### Fixed

- **Web turn liveness, configurable timeouts, and native receipt reconciliation.** Managed DSH Web and Kimi Web prompt turns no longer fail at a hardcoded 300-second ceiling. `turn_timeout_seconds` (for both Web modes) and `inactivity_timeout_seconds` (for DSH Web) default to unbounded while the owned Web Host remains live, with cancel-first expiration settling as `interrupted` before degrading to `uncertain`. Active DSH Web turns expose bounded in-memory activity (`activity_phase`, `active_tool_count`, `activity_sequence`, and `last_activity_at_utc`) without disk churn, and owner-admission reconciliation recovers `uncertain` DSH Web attempts automatically from verifiable native terminal receipts without replaying prompts. [DSH Web](https://igamenovoer.github.io/houmao/reference/run-phase/dsh-web/) · [Kimi Web](https://igamenovoer.github.io/houmao/reference/run-phase/kimi-web/)
- **Emergency interruption during reconciliation and default reminder pausing.** `POST /v1/control/interrupt` now targets verified connected Web hosts while prompt admission is `blocked_reconciliation` instead of returning HTTP 503. Explicit gateway interruption pauses active in-memory reminders by default (`pause_reminders: true`, opt out via `pause_reminders: false` or `houmao-mgr ... --keep-reminders`) so overdue repeating reminders cannot launch a replacement turn before cancellation settles. [Gateway Reminders](https://igamenovoer.github.io/houmao/reference/gateway/operations/reminders/) · [Manager CLI](https://igamenovoer.github.io/houmao/reference/cli/houmao-mgr/)
- **Deferred mail-notifier idle wakeup priority.** When a mail-notifier poll observes mode-eligible inbox mail during an active turn and defers with `busy_skip`, the gateway records pending-wakeup state and wakes the notifier promptly upon returning to idle ahead of overdue reminders, re-verifying live mailbox state before dispatch. [Gateway Mail Notifier](https://igamenovoer.github.io/houmao/reference/gateway/operations/mail-notifier/)
- **Isolated non-root Web execution, startup MCP connectors, and fixture ergonomics.** Root controllers can run DSH Web children under an explicit non-root identity with empty supplementary groups, zero capabilities, explicit Web ports, preserved `0o011` ancestor traversal, and distinct permission-fence diagnostics, while projecting fixed HTTP MCP connectors into native startup configuration. Test fixture helpers now keep diagnostic files in `0o700` `diagnostics/` leaf directories without stripping ancestor traversal bits, handle explicit `--help` output cleanly, and demonstrate `57344` (`56k`) `max_output_tokens` in DeepSeek DSH templates. [DSH Web](https://igamenovoer.github.io/houmao/reference/run-phase/dsh-web/)

### Installation

```bash
uv tool install 'houmao==3.2.3'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.2.3
```

[Compare v3.2.2 and v3.2.3](https://github.com/igamenovoer/houmao/compare/v3.2.2...v3.2.3)

## [3.2.2] - 2026-12-03

### Fixed

- **Service turn liveness and configurable timeouts.** Persistent service turns across Kimi ACP, DSH ACP, Hermes ACP, and Codex app-server no longer fail at a hardcoded 300-second settlement cutoff or 360-second owner-socket read limit. Both `turn_timeout_seconds` and `inactivity_timeout_seconds` now default to unbounded while the service stays healthy, and callers can configure either budget at launch or per prompt through manager CLI and gateway HTTP APIs. Active service owners emit periodic liveness heartbeats and stream bounded live activity (`activity_phase`, `active_tool_count`, `activity_sequence`, and `last_activity_at_utc`). Active tool executions and permission waits pause inactivity accounting, and configured timeouts send native cancellation (`session/cancel` or `turn/interrupt`) first so turns settle cleanly as `interrupted` before falling back to `uncertain`. [Session Lifecycle](https://igamenovoer.github.io/houmao/reference/run-phase/session-lifecycle/) · [Agent Turns CLI](https://igamenovoer.github.io/houmao/reference/cli/agents-turn/)
- **AG-UI live service streaming and default observation window.** `AgUiRunService` now defaults `observation_timeout_seconds` to unbounded for service targets, emits `ACTIVITY_SNAPSHOT` updates and correlated incremental progress events during `handed_off`, and preserves the underlying service turn when an SSE client disconnects. [AG-UI Gateway Reference](https://igamenovoer.github.io/houmao/reference/gateway/ag-ui/)
- **Release-tag documentation redeployment.** The `docs` GitHub Actions workflow now supports manual `workflow_dispatch` runs targeting a published release tag so maintainers can redeploy versioned documentation without pointing links at a branch. [Release Publishing](https://igamenovoer.github.io/houmao/reference/release-publishing/)

### Installation

```bash
uv tool install 'houmao==3.2.2'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.2.2
```

[Compare v3.2.1 and v3.2.2](https://github.com/igamenovoer/houmao/compare/v3.2.1...v3.2.2)

## [3.2.1] - 2026-11-30

### Fixed

- **Hermes service startup diagnostics.** When a managed Hermes service launch or relaunch reaches its 45-second deadline, `houmao-mgr` now reports the last startup step recorded for that attempt. If the step is unknown, the error identifies the outstanding wait for readiness. A verified private provider log is retained through rollback, and the error tells the operator where to open it. [Hermes service reference](https://igamenovoer.github.io/houmao/reference/run-phase/hermes-modes/#service) · [Issue #106](https://github.com/igamenovoer/houmao/issues/106)

### Installation

```bash
uv tool install 'houmao==3.2.1'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.2.1
```

[Compare v3.2.0 and v3.2.1](https://github.com/igamenovoer/houmao/compare/v3.2.0...v3.2.1)

## [3.2.0] - 2026-11-30

### Added

- **Operation discovery.** Use `houmao-mgr agents self --help` offline to explore installed commands. Run `houmao-mgr agents self capabilities` in a managed session to see the operations and plugin instances its signing identity can access. [Manager CLI](https://igamenovoer.github.io/houmao/reference/cli/houmao-mgr/)
- **Managed CCCC chat and deferred Mail.** The optional plugin provides `agents self chat` and `agents self cccc-mail`. Inbox and history show 50-character previews. Use `chat get-body` to export the original bytes, or reconcile a lost write with `agents self operations reconcile OPERATION_ID`. Read and progress updates are silent. [CCCC guide](https://github.com/igamenovoer/houmao/blob/v3.2.0/packages/houmao-cccc/README.md)

### Fixed

- **Kimi Web prompt outcomes.** Task notifications preserve the original prompt identity. A prompt call waits for the native journal to record completion, interruption, or failure. If the host exits first, Houmao reports an uncertain outcome. [Kimi Web](https://igamenovoer.github.io/houmao/reference/run-phase/kimi-web/)

### Upgrade Notes

- Choose the gateway mode at launch. For a bare agent, pass `--no-gateway`. Replace live `gateway attach` and `gateway detach` workflows with a fresh launch in the desired mode. After gateway loss, `relaunch` can retain the signing identity when it verifies the original body and CCCC registration. Use `relaunch --full` to rotate the key. [Gateway lifecycle](https://igamenovoer.github.io/houmao/reference/gateway/operations/lifecycle/)
- Update scripts to use scoped `work submit`, `control prompt`, `control interrupt`, and `email` commands. Raw signed HTTP calls now live under `houmao-mgr internals gateway call`. [Manager CLI](https://igamenovoer.github.io/houmao/reference/cli/houmao-mgr/)
- CCCC users should build the optional `houmao-cccc` 0.4.0 wheel from this tag and install it alongside Houmao 3.2. It requires a protocol 2 receiver with managed chat inbox support. [Plugin installation](https://github.com/igamenovoer/houmao/blob/v3.2.0/packages/houmao-cccc/README.md)

### Installation

```bash
uv tool install 'houmao==3.2.0'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.2.0
```

[Compare v3.1.0 and v3.2.0](https://github.com/igamenovoer/houmao/compare/v3.1.0...v3.2.0)

## [3.1.0] - 2026-11-27

### Added

- **Managed Hermes workers.** Prepare Hermes v0.23.4 once per execution owner, then launch workers in `service` (the default), `tui`, or `headless` mode. Workers share the native gateway and keep separate profiles, credentials, and conversations. Use `--reasoning-level` to select effort in all three modes. [Owner Setup](https://igamenovoer.github.io/houmao/reference/run-phase/hermes-owner-setup/) · [Managed Hermes](https://igamenovoer.github.io/houmao/reference/run-phase/hermes-modes/)
- **Browser access to managed tmux sessions.** Open a live terminal from the owner-local gateway dashboard or request a one-time link with `gateway terminal-entry`. The default link is read-only. Interactive access follows the gateway’s administrator policy, and a keyed gateway requires an enrolled administrator. [Gateway Terminal Access](https://igamenovoer.github.io/houmao/reference/gateway/operations/access/#open-a-managed-tmux-terminal)
- **Named models for test fixtures.** Contributors can select a model by pool key or assign different models to agent slots. The same pool entry can drive raw-client and manager tests. [Fixture Guide](https://github.com/igamenovoer/houmao/blob/v3.1.0/scripts/agents/test-fixtures/README.md#select-models-for-instructional-tests)

### Upgrade Notes

- **Manual tmux adoption has been removed.** Before upgrading, use the owning Houmao version to detach the gateway from any session adopted with `agents self join`. Detaching leaves the provider running. For continued managed control, launch a fresh agent with `houmao-mgr project agents launch`. [Migrating Adopted Sessions](https://igamenovoer.github.io/houmao/reference/run-phase/session-lifecycle/#upgrading-from-manual-session-adoption)
- **Unattended launches now reject conflicting permission settings.** Select `as_is` for custom native approvals or a restricted sandbox, including DSH’s `workspace-write` setting. On relaunch, Houmao checks for conflicts before replacing the running agent. [Launch Policy](https://igamenovoer.github.io/houmao/reference/build-phase/launch-policy/)

### Installation

```bash
uv tool install 'houmao==3.1.0'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.1.0
```

[Compare v3.0.0 and v3.1.0](https://github.com/igamenovoer/houmao/compare/v3.0.0...v3.1.0)

## [3.0.0] - 2026-11-26

### Added

- **Managed run modes and execution profiles.** Select `headless`, `service`, `tui`, or `web` on supported tools. Execution profiles route lifecycle operations to the owning account or context. Launch profiles select a tmux server, and the gateway dashboard links to supported native Web sessions. [Session Lifecycle](https://igamenovoer.github.io/houmao/reference/run-phase/session-lifecycle/)
- **Versioned agent files and public skills.** Edit drafts on enabled skill and MCP mounts and publish against an expected base. The bundled public skills cover gateway access, agent work loops, and operator workflows. [Versioned File Edits](https://igamenovoer.github.io/houmao/reference/gateway/operations/versioned-file-edits/) · [Public Skills](https://github.com/igamenovoer/houmao-skills/tree/v3.0.0)
- **Backend mail filtering.** Offline registry and online Stalwart bindings work independently, including on keyed gateways. On qualified bindings, the mailbox backend applies owner-signed rules and files matching new mail directly in Archive, even while the gateway is stopped. [Agent Mail CLI](https://igamenovoer.github.io/houmao/reference/cli/agents-mail/)
- **Optional CCCC integration.** The independently installed `houmao-cccc` 0.3.0 plugin supports push ASAP by default, timed push batches, scheduled pull, gatewayless pull, and queued chat peek and pop. CCCC requires the patched external receiver protocol 2. [CCCC Integration](https://igamenovoer.github.io/houmao/reference/gateway/cccc/)

### Changed

- **Gateway authorization.** Retained policy supports signed identities, exact grants, and per-principal default fallback. Quoted work requests, direct prompts, and native commands use separate effects. Existing release-candidate observer assignments migrate to exact status grants with fallback disabled for the principal. [Authorization Policy](https://igamenovoer.github.io/houmao/reference/gateway/operations/authorization-policy/)
- **Mailbox API.** Select the `offline` or `online` channel and supply the current `expected_binding_id`. Mail writes return compact receipts. Recipient gateway roles no longer determine ordinary mail delivery. [Gateway Mailbox Contract](https://igamenovoer.github.io/houmao/reference/gateway/contracts/protocol-and-state/)

### Upgrade Notes

- Stop 2.4 agents with 2.4, retain their runtime data, and launch fresh sessions with 3.0. Use `defaults.posture.mode` for launch posture. Move legacy DSH settings to `tool-params.yaml` or `tool_params` and use `tool_params.permissions.sandbox: workspace-write` to retain the earlier DSH workspace boundary. [Launch Profiles](https://igamenovoer.github.io/houmao/getting-started/launch-profiles/) · [Launch Policy](https://igamenovoer.github.io/houmao/reference/build-phase/launch-policy/)
- Enroll an administrator key before exposing a gateway that requires signed access. An initialized empty roster allows open administration. Replace retired `agent.prompt` grants with the appropriate exact effects. [Gateway Access](https://igamenovoer.github.io/houmao/reference/gateway/operations/access/) · [Prompt Grant Migration](https://igamenovoer.github.io/houmao/reference/gateway/operations/authorization-policy/#migrate-prompt-grants)
- Protected mail filtering requires separate owner and backend authorities. Stalwart 0.15.5 passed native Archive filing, and an ordinary mailbox-owner login was refused for protected rule application. A deployment with restricted runtime credentials still needs qualification. [Stalwart Qualification](https://igamenovoer.github.io/houmao/reference/mailbox/operations/stalwart-qualification/#recipient-policy-qualification)

### Installation

```bash
uv tool install 'houmao==3.0.0'
npx skills add https://github.com/igamenovoer/houmao-skills#v3.0.0
```

[Compare v2.4.0 and v3.0.0](https://github.com/igamenovoer/houmao/compare/v2.4.0...v3.0.0)

## [3.0.0rc7] - 2026-11-25

### Added

- **Target-scoped gateway permissions.** Use built-in observer, requester, maintainer, and operator roles with retained default groups. PyCasbin evaluates exact grants, and work requests, direct prompts, and native commands have separate permissions. [Authorization Policy](https://igamenovoer.github.io/houmao/reference/gateway/operations/authorization-policy/)
- **Versioned agent files.** Edit and save drafts on enabled mounts, then publish against an expected base. Qualified managed agents can schedule self-publication with `--when-idle`. [Versioned File Edits](https://igamenovoer.github.io/houmao/reference/gateway/operations/versioned-file-edits/)
- **Local email setup.** A fresh checkout can prepare its Docker images and provision Stalwart and Cypht with admin and operator mailboxes on `houmao.localhost`. [Setup Guide](https://github.com/igamenovoer/houmao/blob/v3.0.0rc7/dockers/email-system/README.md)

### Changed

- The CLI and gateway dashboard report open and keyed policy, explain signer requirements, and give next steps when file publication encounters a busy agent. [Issue #97](https://github.com/igamenovoer/houmao/issues/97)
- Manager mail writes return compact receipts. Use `mail peek` with the returned reference to inspect the message. [Agent Mail CLI](https://igamenovoer.github.io/houmao/reference/cli/agents-mail/)
- Managed launches use prompt header version 2. The packaged skills cover gateway access and file edits, and standalone skills declare their release version under YAML `metadata`.

### Notes

- Follow the authorization cutover for existing gateways and relaunch agents to register their managed-self keys. Migrate retired `agent.prompt` grants to the effects appropriate to each caller. [Authorization Policy](https://igamenovoer.github.io/houmao/reference/gateway/operations/authorization-policy/)
- Install with `uv tool install 'houmao==3.0.0rc7'`. For the matching public skills, use `npx skills add https://github.com/igamenovoer/houmao-skills#v3.0.0rc7`.
- [Compare v3.0.0rc6 and v3.0.0rc7](https://github.com/igamenovoer/houmao/compare/v3.0.0rc6...v3.0.0rc7)

## [3.0.0rc6] - 2026-11-24

### Added

- **Tmux server selection.** Launch profiles and one-shot launches can select the user's default server, a fresh private server, an existing socket, or the shared Houmao server. Houmao starts its shared server on demand and resumes each agent on its recorded socket. [Launch Profiles](https://igamenovoer.github.io/houmao/getting-started/launch-profiles/#choosing-a-tmux-server)
- **Public gateway dashboard.** Open the gateway in a browser for a summary and a link to its native Web interface when available. [Gateway Access](https://igamenovoer.github.io/houmao/reference/gateway/operations/access/#open-a-live-web-agent)

### Changed

- **Kimi native configuration.** Managed launches read provider and model settings from `config.toml`. A model's ordered `support_efforts` maps numeric reasoning levels to its native labels. [Kimi Configuration](https://igamenovoer.github.io/houmao/reference/build-phase/launch-policy/#kimi-native-configuration)
- **Tmux-backed fixtures.** Local managed and raw terminal or Web fixtures share the Houmao server by default. Prepare a fixture with `--tmux-server new` to give it a private server.

### Fixed

- Discover and contact managed peers across tmux servers using registry and manifest records. Managed self queries resolve from the runtime manifest, and provider startup uses the resolved launch environment.
- Open the recorded DSH Web conversation in its native Workspace, including before its first prompt.
- Accept supported agent tool releases and release candidates at or above the applicable version floor.

### Notes

- Install with `uv tool install 'houmao==3.0.0rc6'`. For the matching public skills, use `npx skills add https://github.com/igamenovoer/houmao-skills#v3.0.0rc6`.
- [Compare v3.0.0rc5 and v3.0.0rc6](https://github.com/igamenovoer/houmao/compare/v3.0.0rc5...v3.0.0rc6)

## [3.0.0rc5] - 2026-11-20

### Changed

- **Empty-roster access.** An agent with a valid empty admin roster accepts anonymous calls to enabled private and admin operations on its gateway and through selected-agent passive routes. The first key restores signed access. Enroll a key before upgrading any reachable gateway whose callers should require proof. [Gateway Access](https://igamenovoer.github.io/houmao/reference/gateway/operations/access/)
- **Web entry.** The bare owner-local entry URL opens the live DSH or Kimi Web interface directly with an empty roster. The scoped `gateway web-entry` command can request its usual one-time link unsigned in that mode.
- **Endpoint metadata.** Strict consumers of the gateway descriptor should accept `private_proof` values `none` for open policy and `unavailable` when required policy cannot be read.

### Fixed

- **Interactive key paths.** The Web login form trims surrounding whitespace before handling the local private-key path. A field that becomes empty selects the local SSH agent. [Issue #89](https://github.com/igamenovoer/houmao/issues/89)

### Notes

- Restart running gateways after upgrading. Install with `uv tool install 'houmao==3.0.0rc5'`. For the matching public skills, use `npx skills add https://github.com/igamenovoer/houmao-skills#v3.0.0rc5`.
- [Compare v3.0.0rc4 and v3.0.0rc5](https://github.com/igamenovoer/houmao/compare/v3.0.0rc4...v3.0.0rc5)

## [3.0.0rc4] - 2026-11-20

### Changed

- **Unattended launch permissions.** Houmao fills omitted native permission settings with the broadest supported unattended defaults and honors explicit configurable tool parameters. To retain DSH's previous workspace boundary, set `tool_params.permissions.sandbox` to `workspace-write` in the specialist or launch profile. [Launch Policy](https://igamenovoer.github.io/houmao/reference/build-phase/launch-policy/)

### Added

- **Gateway browser entry.** Enrolled admins can open a live DSH or Kimi Web agent from the owner-local gateway. The browser offers a terminal command that signs a challenge locally. `gateway web-entry` issues a short-lived link for signed automation. [Gateway Access](https://igamenovoer.github.io/houmao/reference/gateway/operations/access/#open-a-live-web-agent)
- **Operator manual.** Run `houmao-mgr manual` to find bundled guides for setup, launch, operations, communication, and coordination.
- **Headless pane display options.** Choose `--headless-display-style` and `--headless-display-detail` on project launch or save them in a specialist-backed profile. Resume and relaunch use the instance's recorded settings. [Headless Display Options](https://igamenovoer.github.io/houmao/reference/cli/houmao-mgr/#headless-display-options)

### Notes

- Install with `uv tool install 'houmao==3.0.0rc4'`. For the matching public skills, use `npx skills add https://github.com/igamenovoer/houmao-skills#v3.0.0rc4`.
- [Compare v3.0.0rc3 and v3.0.0rc4](https://github.com/igamenovoer/houmao/compare/v3.0.0rc3...v3.0.0rc4)

## [3.0.0rc3] - 2026-11-19

### Changed

- **Managed run modes.** Select `headless`, `service`, `tui`, or `web` with `--mode` or a launch profile's `defaults.posture.mode`. Configure prompt policy independently. Launch and inspection report the selected mode, backend, and native browser or terminal handoff when available.
- **Shared lifecycle and control.** The manager and authenticated gateway use the current execution owner for prompt admission, interruption, and state. Passive API and AG-UI clients expose state and outcomes for supported managed sessions.
- **Upgrade from RC2.** Stop existing agents with RC2 before upgrading and launch fresh sessions under RC3. Replace `defaults.posture.headless` with `defaults.posture.mode`. RC2 DSH over ACP maps to `service`. Select `headless` for DSH's new one-shot CLI worker.

### Added

- **Native DSH headless and persistent services.** DSH headless runs one CLI worker per prompt. Service mode keeps DSH ACP, Kimi Code ACP, or Codex app-server running across prompts.
- **Kimi Web.** The browser and Houmao control the same native conversation. Houmao checks readiness before sending and reports Kimi's queued receipt if a browser prompt starts in the gap.

### Notes

- Install with `uv tool install 'houmao==3.0.0rc3'`. For the matching public skills, use `npx skills add https://github.com/igamenovoer/houmao-skills#v3.0.0rc3`.
- See the [Session Lifecycle Guide](https://igamenovoer.github.io/houmao/reference/run-phase/session-lifecycle/) for mode selection and [the release comparison](https://github.com/igamenovoer/houmao/compare/v3.0.0rc2...v3.0.0rc3) for the full change range.

## [3.0.0rc2] - 2026-11-18

### Changed

- **Per-tool launch parameters.** Houmao merges tool defaults, setup files, presets or specialists, launch profiles, and one-shot overrides. Managed launches validate the selected model, backend, and credential binding before a force takeover.
- **DSH configuration migration.** Move `dsh-setup.yaml` settings to `tool-params.yaml` or a higher `tool_params` layer. Select the model with `model.name`, replace numbered model reasoning maps with `reasoning_efforts`, and configure endpoint and API-key roles through `project credentials dsh`. Declare MCP credential values as `env_ref` references.
- **DSH version support.** Houmao accepts DeepSeek Harness releases and release candidates from `0.2.2-rc.1` onward. Native qualification used `0.2.2-rc.3`.

### Added

- **Native DSH provider options.** DSH supports four pi-ai wire protocols, route and model compatibility settings, retry policy, and named reasoning slots. Self-hosted OpenAI Chat Completions can use endpoint-only credentials.
- **DSH startup and failure diagnostics.** ACP and Web use one unattended permission preset. Provider and startup errors report sanitized details.

### Notes

- Install with `python -m pip install houmao==3.0.0rc2`. For the matching public skills, use `npx skills add https://github.com/igamenovoer/houmao-skills#v3.0.0rc2`.
- See the [DSH Headless Reference](https://igamenovoer.github.io/houmao/reference/run-phase/dsh-headless/) for provider and migration details and the [release comparison](https://github.com/igamenovoer/houmao/compare/v3.0.0rc1...v3.0.0rc2) for the full change range.

## [3.0.0rc1] - 2026-11-18

### Changed

- **Authenticated gateway access.** Private routes require signed proof from the current managed session or an enrolled admin, including on loopback. Admin routes require enrolled admin proof once the roster contains a key. A reachable gateway with an empty admin roster still permits anonymous admin operations. Provision admin keys before exposing a listener and configure remote clients to verify HTTPS. Public notifications and enabled public prompts accept one-way submissions.
- **Explicit mailbox bindings.** Offline registry and online Stalwart bindings are managed independently. Gateway mailbox callers select a channel and supply the current binding ID. Listing returns metadata, with message bodies retrieved through the read operation. Stalwart synchronization uses bounded metadata pagination.
- **Execution owner metadata.** Managed runtime manifests use schema v5 and registry records use schema v4. Stop existing sessions with the previous version, retain their runtime data for reference, and launch fresh sessions with 3.0 before using the new owner routing and gateway access features.

### Added

- **Owner-aware launch and control.** Execution profiles route supported lifecycle, inspection, and gateway operations to the account or context that owns the session through sudo, SSH, or Docker exec.
- **DSH backends.** Managed launch supports headless DSH over ACP and interactive DSH through its web interface.
- **Native-home inspection and refresh.** Operators can inspect a managed agent's native home and refresh supported state without restarting its session.
- **Durable usage records.** Finalized usage records are available through the runtime and the gateway.
- **Gateway plugins and CCCC.** A supported Python SDK lets plugins declare routes and capabilities. The optional `houmao-cccc` distribution adds CCCC chat and deferred mail for managed agents.

### Notes

- Install the candidate explicitly with `python -m pip install houmao==3.0.0rc1`. Use `npx skills add https://github.com/igamenovoer/houmao-skills#v3.0.0rc1` for the matching public skills.
- See the [Gateway Access Guide](https://igamenovoer.github.io/houmao/reference/gateway/operations/access/) for enrollment and deployment, and the [release comparison](https://github.com/igamenovoer/houmao/compare/v2.4.0...v3.0.0rc1) for the full change range.

## [2.4.0] - 2026-10-22

### Added

- **CLI hook observation channel**: a new `hook_observation` core package (collector, emitter, settings generator) turns CLI tool hooks into a live activity-posture signal, injected as a managed-home settings merge. Hook observation is wired into managed launch, tracker merge, and recorder replay, and hook posture gates now feed gateway admission and passive observation surfaces.
- **Claude hook observation adapter**: Claude Code hooks feed the channel, qualified by a recorded debug campaign and a documented live smoke run.
- **Codex hook observation adapter**: Codex hooks feed the channel, with tracking and launch reference coverage and a managed-path live smoke harness.
- **Kimi hook observation adapter**: a Kimi hooks generator, normalizer, and reducer rules feed the channel, gated by Kimi install path and enablement checks, wired into managed launch and launch policy, and merged into TUI tracked state, with a managed-path live smoke harness and tracking, launch, and signal reference coverage.

### Fixed

- **TUI interrupt override and hook latch correctness**: the TUI interrupt override is constrained by turn epoch, collector stop is detected, and the hook latch persists through staleness.

### Docs

- Archived the `add-cli-hook-observation-channel`, `add-codex-hook-observation`, and `add-kimi-hook-observation` OpenSpec changes and synced their delta specs into the main specs; published the Claude and Codex hook observation debug campaigns under `context/campaigns/`.

### Notes

- This release bumps the minor segment for the hook observation channel and its three CLI adapters, each qualified by live managed-path smoke harnesses.
- The `gh release create v2.4.0` event triggers `pypi-release.yml`, `docs.yml`, and the houmao-skills sync workflow.

## [2.3.0] - 2026-10-16

### Changed

- **BREAKING: Kimi Code support floor raised to 2.1.1**: managed launch and TUI tracking now require Kimi Code 2.1.1 or later, with no upper version limit. Older or unparseable versions fail explicitly with an unsupported-version error instead of silently selecting a degraded detector, and the 0.x-era fallback profile is removed. The rebuilt 2.1.x detector, qualified against blind-labeled live recordings, recognizes current activity labels (including subagent rows and context compaction), spinner-union busy evidence, and approval/question/trust/goal modals as active-but-blocked instead of idle-ready; the composer correctly accepts queued input while busy, and stale interrupt notices no longer mask real activity.
- **BREAKING: Codex support floor raised to 0.162.1**: managed launch and TUI tracking now require Codex 0.162.1 or later with the same explicit unsupported-version error surface; the fallback and pre-0.162 profiles are removed. The rebuilt detector reads the 0.162 status row before assistant prose (context compaction no longer reports ready), recognizes the `Worked for` completion dock, current modal surfaces (workspace trust, model picker, warnings, send-input dialog), and queued-echo pending input. Provider maintenance turns such as compaction no longer erase the previous prompt turn's recorded outcome.
- **BREAKING: the `codex_app_server` backend is blocked**: it has not been qualified against current Codex releases and is now rejected at launch as unmaintained, with the error naming the maintained alternatives (`codex_headless`, `local_interactive`). Sessions referencing it must relaunch on a maintained backend.
- **BREAKING: Claude Code support floor raised to 2.1.296**: managed launch and TUI tracking now require Claude Code 2.1.296 or later; the fallback detector is removed. The rebuilt detector shields every operator modal (trust dialog, approval panels, model picker) from reading as ready, tracks the `✻`-verb completion dock, keeps busy detection on the interrupt footer, reads queued input from the composer placeholder, and infers silent Esc aborts, slash-menu blinks, and modal restores over a ten-minute temporal window. Unattended startup was re-qualified live against 2.1.296's auto permission mode and always-on trust dialog.
- **BREAKING: a visible composer draft no longer erases the recorded turn outcome**: across all tracked TUIs, latched terminal results (success, interrupted) survive restored or in-progress drafts and clear only on explicit input submission or newer active-turn evidence.

### Fixed

- **Pixi asciinema task dispatch**: `pixi run asciinema` now selects the downloaded standalone binary matching the host architecture instead of a single hardcoded one.
- **Release automation accepts current package metadata**: the pinned twine floor moves to 7.x in both the Pixi environment and the `pypi-release` workflow, so `twine check` accepts the Metadata-Version 2.5 that current hatchling emits instead of failing the release build.

### Docs

- Archived the Kimi 2.1.1, Codex 0.162.1, and Claude 2.1.296 floor-raise OpenSpec changes, and published the three blind-labeled TUI parsing debug campaigns (frozen recordings, labeling rubrics, repair reports) under `context/campaigns/debug/`.
- Corrected the README Kimi Code requirement, which still named the superseded 0.34.0 floor.

### Notes

- This release bumps the minor segment for the three CLI floor raises and the rebuilt TUI detectors, each verified by a qualification gate that replays frozen blind-labeled sessions with zero false-ready tolerance.
- Migration: upgrade to Kimi Code 2.1.1+, Codex 0.162.1+, and Claude Code 2.1.296+; move any `codex_app_server` sessions to `codex_headless` or `local_interactive`.
- The `gh release create v2.3.0` event triggers `pypi-release.yml`, `docs.yml`, and the houmao-skills sync workflow.

## [2.2.0] - 2026-08-09

### Added

- **Native Kimi system prompts**: managed Kimi launches now use Kimi Code's native system prompt instead of a Houmao-managed replacement, keeping role behavior aligned with the tool's own prompt evolution.
- **Kimi workspace-trust pre-seeding for unattended launches**: Houmao writes the provider workspace-trust record during launch planning for unattended Kimi launches, so a fresh headless or TUI launch in a never-seen workdir no longer blocks on the interactive "Trust this folder?" modal. `as_is` launches keep the native trust UX.
- **Houmao development install skill**: the new `houmao-dev-install` development skill installs the current checkout as an editable user-space uv tool with a commit-stamped local version and refreshes packaged Houmao system skills and development-skill copies in a project.
- **Agent definition authoring guidance**: the agent-definition routine now ships authoring readmes, including a complete `swe-critic` example with intent source, derived materialization, and deploy contracts.

### Fixed

- **tmux pane commands run through a bash login shell**: the headless runner and local-interactive backend wrap pane commands in `bash -lc` instead of `sh -lc`, fixing pane startup failures and headless turn hangs on systems where `/bin/sh` is dash and the login profile chain contains bash-only syntax.

### Docs

- Archived the completed agent definition and Kimi native-prompt OpenSpec changes.

### Notes

- This release bumps the minor segment for the Kimi launch-runtime capabilities and the new development-install and agent-authoring surfaces.

## [2.1.0] - 2026-07-24

### Added

- **Reusable agent definition deployments**: operators can deploy predefined agent blueprints from the repository through a managed lifecycle.
- **Predefined blueprint proposal**: the operator path can propose a new agent blueprint before it is added to the reusable deployment catalog.

### Docs

- **Agent definition OpenSpec change split**: the agent definition OpenSpec change was reorganized into focused artifacts.
- **Agent loop correctness evaluator feature design**: drafted the feature requirement for a future `houmao-agent-loop-evaluator` skill that teaches operators to design and run bounded correctness tests for agent loops.

### Notes

- This release bumps the minor segment for new agent-definition deployment capabilities and supporting design work.

## [2.0.0] - 2026-07-22

### Added

- **Actor-aware system-skill entrypoints**: `houmao-admin-entrypoint` routes human-operator work, while `houmao-agent-entrypoint` routes work performed by Houmao-managed agents. Each entrypoint identifies its actor before delegating to shared routines, so overlapping commands can follow the correct logical path.
- **Direct advanced and loop skill surfaces**: `houmao-shared-routines`, `houmao-agent-loop-pro`, and `houmao-agent-loop-lite` remain public top-level skills for explicit invocation. Advanced users can bypass entrypoint routing, and existing manual loop workflows keep stable skill names.
- **Version diagnostics for installed skills**: all six public top-level skills declare the release in `houmao_version` frontmatter. `houmao-mgr system-skills doctor` checks installed content, configuration evidence, and per-skill version matches without enforcing them during installation or execution.
- **Agent behavior test catalog**: the new `houmao-dev-behavior-testing` development skill groups context-sensitive manual and implicit invocation cases by functional area and `minimal`, `normal`, `extended`, or `complete` coverage. The existing TUI-focused workflow is now named `houmao-dev-tui-testing`.
- **Dedicated versioned skill repository**: public system skills are published at [`igamenovoer/houmao-skills`](https://github.com/igamenovoer/houmao-skills). Its root is directly installable with `npx skills add`, stable releases advance `main`, and every Houmao release creates the matching immutable tag.

### Changed

- **BREAKING: system skills are now a static six-root collection**: Houmao no longer composes or generates skills at runtime. Installations copy or link complete checked-in skill directories, including the shared routine children, so the same collection works through `houmao-mgr`, copy-paste installation, and the Skills CLI.
- **BREAKING: shared commands use parent-scoped subskill entrypoints**: the actor entrypoints list relevant commands and routines but route their execution to `houmao-shared-routines`, whose child entrypoints use the `SKILL-MAIN.md` convention. Existing installations of the former flat skill set must be reinstalled.
- **BREAKING: invocation policy now follows skill role**: the two actor entrypoints support narrow implicit invocation in actor-appropriate contexts. `houmao-admin-welcome` is manual-only, and shared routines plus both loop skills require explicit invocation.
- **BREAKING: installation state uses `houmao-skill-config.json`**: the minimal config records the schema, Houmao version, projection mode, and installed skills. The former generic receipt is unsupported; reinstall system skills to create current state.
- **Release publication now owns skill synchronization**: publishing a Houmao GitHub release validates the static collection, updates the dedicated skill repository, and creates the corresponding skill tag. Prereleases publish tags without advancing its stable `main` branch.

### Docs

- Reworked the README and onboarding documentation around a newcomer-first path, clear audience signposting, the actor-specific skill model, direct Skills CLI installation, version pinning, diagnostics, and release publication.

### Notes

- This release bumps the major segment because the packaged skill layout, routing contract, invocation policy, and installation state format all changed incompatibly.
- The `v2.0.0` GitHub release publishes the Python distribution and documentation, then publishes the six public system skills under the matching `houmao-skills` tag.

## [1.2.1] - 2026-07-15

### Changed

- **Agent loop skills now require upfront planning**: `houmao-agent-loop-pro` and `houmao-agent-loop-lite` open with a reminder to use the internal todo-list planning tool before taking any action, because loop authoring and execution are complex, multi-stage processes.
- **Completed OpenSpec changes were archived**: delta specs from finished changes were synced into `openspec/specs/`, and the active change directories were moved to `openspec/changes/archive/2026-07-15-*`.
- **Tailmux submodule was bumped** to pick up `xterm`, `xterm-addon-fit`, and `dockview-core` dependencies used by the live TUI viewer.

### Docs

- Added reference documentation covering gateway prompt-admission behavior and how TUI observation feeds admission decisions.

## [1.2.0] - 2026-07-15

### Added

- **Pending-input TUI state tracking**: Claude Code, Codex, and Kimi Code tracking now reports whether each TUI has a prompt queued in its native input queue, alongside the ready posture used to decide whether a new prompt can run immediately.
- **Explicit gateway prompt-admission policies**: prompt submission can require an immediately ready TUI, allow a busy TUI only when no prompt is already pending, or submit regardless of readiness and pending input. Admission decisions and their observed state are exposed through the gateway contracts and CLI.
- **TUI tracking qualification tooling**: high-frequency tmux recording, ground-truth labeling, replay at varied capture cadences, comparison, review-video rendering, short transition cases, and long-horizon pressure cases now form a reusable development test workflow backed by a vendored Boltons test project.

### Changed

- **BREAKING: Gemini CLI support was removed**: TUI and headless launch paths, configuration, credentials, fixtures, documentation, and packaged skills no longer expose Gemini CLI support or compatibility shims.
- **Codex and Kimi Code integrations were refreshed**: maintained version floors, launch arguments, headless output handling, model mappings, and TUI signal profiles now match the current CLIs. Codex GPT-5.6 mappings expose six ordered reasoning levels where supported by the selected model.
- **Development skills were reorganized**: repository-only agent-launch and testing skills now live under `skillset/dev`, while runtime system skills remain available through the development-facing `skillset/runtime` projection.

### Fixed

- **Ready-versus-busy classification was hardened**: Claude Code, Codex, and Kimi Code detectors now distinguish editable prompt posture from active generation, overlays, queued input, and transient transitions more reliably, preventing managed prompt submission from remaining falsely blocked after an agent becomes ready.
- **Pending-input admission is conservative**: the default ready-only policy rejects the rare inconsistent state where a TUI appears ready but still reports queued input, and Claude pending-input detection uses structural and style signals instead of brittle exact suggestion text.

### Notes

- This release bumps the minor segment for the breaking Gemini CLI removal, the new pending-input state contract and admission policies, and the refreshed Codex and Kimi Code integrations.
- The `gh release create v1.2.0` event triggers `pypi-release.yml`, `docs.yml`, and the stable tool-skills sync workflow dispatch.

## [1.1.1] - 2026-06-15

### Changed

- **System-skill installation gained a universal target**: Houmao-owned skills can be projected into the cross-client `~/.agents/skills` convention as well as supported tool-specific homes.
- **Credential guidance was refreshed**: packaged credential-management guidance added Kimi Code OAuth login handling and clearer Claude and Codex login diagnostics.

### Notes

- This patch release synchronized the packaged system skills and credential guidance before the 1.2 development line.

## [1.1.0] - 2026-06-15

### Added

- **AG-UI integration and workbench**: agents can now author AG-UI messages, attach per-agent AG-UI destinations, stream runs and graphics, and inspect them through a Fastify-backed workbench with agent discovery, tmux tabs, agent picking, debug-agent flows, and client-side event caching.
- **Template graphics and renderer guidance**: AG-UI support now includes Plotly 2D template graphics, Vega-Lite graphics, generated Plotly trace metadata, and docs/examples for custom browser renderers.
- **Kimi Code runtime support**: Houmao now includes Kimi headless and TUI launch/runtime support, TUI signal profiles, fixture credentials, starter agent assets, shared TUI tracking scenarios, and a manual Kimi writer-team demo.
- **Automatic and extension skills**: managed agents can receive auto system-prompt skill guidance, and the graphing helper is now the default-installed `houmao-ext-graphing` extension skill rather than a utility skill.

### Changed

- **Passive server no longer requires a project overlay**: passive-server lifecycle, discovery, and headless management flows now work through direct server configuration and maintained `houmao-passive-server` surfaces.
- **System skill routing was tightened**: loop clarify commands now use ASCII diagrams for in-TUI chat while keeping artifacts renderable Markdown, AG-UI protocol and implementation guidance are split, and non-extension skills avoid depending on optional extension skills.
- **Docs and OpenSpec state were synchronized**: README, getting-started docs, CLI references, gateway docs, run-phase docs, and archived change artifacts now match the current implementation and system-skill catalog.

### Fixed

- **Workbench and tmux attachment reliability**: the AG-UI workbench now handles tmux refresh/startup graphics and attachment state more consistently across browser and real-agent smoke flows.
- **Launch policy value preservation**: launch policy handling now preserves float TOML values instead of coercing them through the wrong shape.
- **Claude suggestion detection**: gateway context recovery now treats Claude ghost suggestions as non-editing states so notifier flows are not blocked by stale suggestion UI.

### Notes

- This release bumps the minor segment for the AG-UI workbench and messaging stack, Kimi runtime support, auto/extension skill surfaces, and the refreshed documentation/spec baseline.
- The `gh release create v1.1.0` event triggers `pypi-release.yml`, `docs.yml`, and the stable tool-skills sync workflow dispatch.

## [1.0.0] - 2026-06-03

### Added

- **Scoped managed-agent CLI families**: `houmao-mgr agents` now uses explicit `global`, `single`, `self`, and `external` scopes for fleet inspection, selected-agent lifecycle/control, current-session operations, and communication-only remote imports.
- **Agent-authored config drafts**: `houmao-mgr internals config-drafts` generates compact schema-backed drafts for project specialists, project profiles, and native launch dossiers, with JSON error guidance that returns the expected schema and example payload when callers provide malformed intent.
- **Project-aware native-agent command surfaces**: project targeting and provider-aligned native-agent surfaces were consolidated around maintained `project ...` and `internals native-agent ...` command families.
- **Release automation and stable skill sync**: published GitHub releases build and validate the wheel and sdist, publish through PyPI trusted publishing, deploy docs from the release tag, and dispatch the Houmao tool-skills mirror on the stable branch.

### Changed

- **Command-template rendering retired from the primary authoring path**: executable command construction now favors direct maintained commands, while config drafts own supported YAML authoring shapes.
- **Houmao touring now starts from state and routes fast paths more directly**: the touring skill has an explicit first-look workflow, hides project-ready fast paths until a project overlay exists, and makes Single Agent Full Run try `create-agent-fast-forward` before separately walking credential, specialist, or profile setup.
- **Agent-definition fast-forward prepares mailbox-backed launch defaults**: `create-agent-fast-forward` now initializes mailbox readiness, stores filesystem mailbox posture on the generated project profile, and leaves per-agent mailbox registration to launch-time safe bootstrap.
- **System skills now track the scoped CLI vocabulary**: packaged skills route project setup, agent definition, instance lifecycle, messaging, gateway, mailbox, memory, and inspection work through their current owners.

### Fixed

- **CLI diagnostics for JSON authoring failures**: config-draft intent parsing now gives callers the schema and example needed to fix missing or incorrectly nested fields.
- **Touring fast paths no longer bypass project setup**: bare `$houmao-touring` in a blank workspace offers only project creation, subsystem exploration, and inspection until a Houmao project overlay exists.
- **Plain agent fixtures and packaged guidance were refreshed for current command shapes**: tests and skill contracts now align on the scoped `houmao-mgr` surfaces.

### Notes

- This stable release promotes the 0.11.0 release-candidate line and includes the post-RC scoped CLI, release publishing, and packaged skill-routing refinements.
- The `gh release create v1.0.0` event triggers `pypi-release.yml`, `docs.yml`, and the stable tool-skills sync workflow dispatch.

## [0.11.0rc1] - 2026-06-02

### Added

- **Minimal config drafts for agent-authored project YAML**: `houmao-mgr internals config-drafts` now generates compact model-backed drafts for easy specialists, easy profiles, and raw launch profiles with fixed lane/source semantics and required credential references.
- **Code-first command-template registry modules and YAML export**: command templates are organized by family modules and can be exported deterministically as YAML for maintainer inspection.

### Changed

- **Agent-definition and memory skills now route config authoring through the smaller contract**: packaged skill guidance uses config drafts for minimal profile/specialist documents and keeps full customization on maintained project subcommands.
- **Command templates remain argv-oriented**: command-template rendering stays available for executable command construction while config drafts own supported YAML authoring shapes.
- **Release-candidate skill sync is isolated from stable skill installs**: prerelease GitHub releases now dispatch `igamenovoer/tool-skills` syncs to its `release-candidates` branch, while stable releases continue syncing the mini project on `main`.

### Notes

- This is a release candidate for the next minor release.
- The `gh release create v0.11.0rc1 --prerelease` event triggers `pypi-release.yml`, `docs.yml`, and the tool-skills sync workflow dispatch.

## [0.10.1] - 2026-05-19

### Fixed

- **Skills CLI install path now uses the small tool-skills distribution repo**: README and docs now recommend `npx skills add igamenovoer/tool-skills/houmao`, avoiding a full Houmao source-repository clone for ordinary system-skill installs.
- **Houmao release sync now targets the shared tool-skills repository**: the release workflow dispatches `igamenovoer/tool-skills` so published Houmao releases refresh the `houmao/` tool namespace used by `npx skills add`.

### Notes

- This release bumps the patch segment for the system-skill distribution and install-instruction fix.
- The `gh release create v0.10.1` event triggers `pypi-release.yml`, `docs.yml`, and the tool-skills sync workflow dispatch.

## [0.10.0] - 2026-05-14

### Added

- **`houmao-agent-loop-pro` system skill**: new topology-aware loop authoring and execution workflow with intention scaffolds, generated execplan contracts, validation helpers, launch/prepare/start/resume/status controls, and reusable reference material for generated loop directories.
- **`houmao-agent-loop-lite` system skill**: new lightweight Markdown/direct-SQL loop workflow for typed template generation, generated skills, and small operator-driven loop runs.
- **System skill help operation**: `houmao-mgr system-skills` now exposes help-oriented lookup behavior so operators can discover packaged skill surfaces more directly.
- **Launch-profile skill overlays and mailbox message clearing**: launch profiles can layer skill overlays, and mailbox tooling now includes account-scoped message clear support for managed mailbox cleanup.

### Changed

- **Agent definition workflow unified**: role, recipe, raw-profile, specialist, profile, create-agent-fast-forward, launch-agent, and stop-agent guidance now routes through the canonical `houmao-agent-definition` skill, with the older specialist wrapper kept only as a compatibility entrypoint.
- **Loop authoring guidance moved to the pro/lite model**: pairwise-v5 execplan guidance, workspace preparation, harness/scaffold generation, operator controls, terminology, and documentation were consolidated into the new pro skill and supporting docs.
- **Legacy loop skills retired from the primary surface**: legacy pairwise/generic loop skills now point users toward current pro/lite workflows while preserving archived reference material.
- **System skill install and input-question guidance refreshed**: README, docs, catalog metadata, OpenSpec specs, and bundled skill instructions now align on current install behavior, input-question conventions, and OpenAI-compatible agent defaults.

### Notes

- This release bumps the minor segment for the new pro/lite loop-authoring surfaces, the unified agent-definition workflow, system-skill help, and the launch-profile/mailbox management additions.
- The `gh release create v0.10.0` event triggers both `pypi-release.yml` (PyPI publish via OIDC trusted publishing) and `docs.yml` (GitHub Pages deploy from the release tag).

## [0.9.1] - 2026-04-29

### Fixed

- **Stale/degraded managed-agent lifecycle recovery**: `houmao-mgr agents stop` and `houmao-mgr agents relaunch` now recover more cleanly from stale or degraded local managed-agent state.
- **Stopped continuity preserved on stale-active relaunch failures**: failed relaunch paths keep recoverable stopped-agent continuity instead of discarding useful state.
- **Stop-failure guidance improved**: failures now surface exact cleanup, retry, and relaunch follow-up commands.
- **Historical CAO inventory labeling**: retired external `cao-server` upstream inventory coverage is now marked historical when the pinned source is absent.

### Notes

- This release bumped the patch segment for lifecycle recovery fixes and closed issues #56 and #57.
- The `gh release create v0.9.1` event triggered both `pypi-release.yml` (PyPI publish via OIDC trusted publishing) and `docs.yml` (GitHub Pages deploy from the release tag).

## [0.9.0] - 2026-04-28

### Added

- **Gateway diagnostic logging**: gateways now support opt-in rotating diagnostic logs under the gateway-owned log directory. The new diagnostics capture safe HTTP, validation, mailbox, queue/control, reminder, and notifier evidence without raw prompt text, message bodies, attachments, auth headers, cookies, bearer tokens, credential material, or environment secrets. Consecutive warning/error duplicates are summarized with suppressed-count entries, and cleanup treats diagnostic logs as removable runtime log artifacts while preserving durable gateway state.
- **`houmao-agent-loop-pairwise-v4` system skill**: new template-driven workspace-aware pairwise loop skill for rich task-note contracts. V4 keeps the pairwise-v3 memo-first lifecycle and workspace posture while adding strict generated document templates, role-local agent notes, reporting/bookkeeping scaffolds, source-constraint extraction/projection, and coverage audits for policy-bearing rules.

### Changed

- **Loop-skill docs and catalog guidance now include v4**: README, the loop authoring guide, system-skills overview, catalog/install specs, and default install wording now list all four pairwise variants plus the generic loop skill.
- **Gateway reference and cleanup specs synced**: OpenSpec main specs now include the diagnostic logging contract, safe redaction boundary, deduplication behavior, documentation requirements, and runtime-log cleanup handling.

### Notes

- This release bumps the minor segment for the new gateway diagnostic logging surface and the new pairwise-v4 loop-authoring skill.
- The `gh release create v0.9.0` event triggers both `pypi-release.yml` (PyPI publish via OIDC trusted publishing) and `docs.yml` (GitHub Pages deploy from the release tag).

## [0.8.3] - 2026-04-24

### Fixed

- **`--with-skill` no longer risks deleting caller-owned source trees**: project skill import/update flows now treat user-provided skill paths as read-only sources, mutating only Houmao-managed lexical paths under `.houmao/`. Symlink-backed managed artifacts are unlinked or replaced safely instead of recursively deleting through the symlink target.
- **`project migrate` no longer rewrites repo-owned skill directories through symlinked compatibility paths**: migration now preserves caller-owned skill trees while canonicalizing managed project content, closing the self-symlink / symlink-loop failure mode reported against pending-migration overlays.
- **Owned-path cleanup is enforced across credentials, runtime cleanup, registry cleanup, and server-managed headless storage**: destructive operations now require declared Houmao-owned roots and refuse to follow symlink escapes outside those roots.

### Notes

- This release bumps the patch segment for the `--with-skill` source-deletion fix, the `project migrate` self-symlink fix, and the broader owned-path mutation hardening work.
- The `gh release create v0.8.3` event triggers both `pypi-release.yml` (PyPI publish via OIDC trusted publishing) and `docs.yml` (GitHub Pages deploy from the release tag).

## [0.8.2] - 2026-04-22
### Added

- **Plan-owned pairwise-v3 template bundles**: `houmao-agent-loop-pairwise-v3` bundle plans can now generate a `<plan-output-dir>/templates/` tree with reusable reporting and bookkeeping scaffolds. Reporting templates are derived from the reporting contract, bookkeeping templates remain task-shaped, and the skill now makes bundle form the default whenever reusable templates are part of the run contract.

### Changed

- **Preserved-home reuse is now stopped-agent restart continuity**: `--reuse-home` on `houmao-mgr agents launch` and `houmao-mgr project easy instance launch` now restarts one stopped logical managed agent on its preserved home instead of treating the path as a fresh launch variant. Restart uses current profile or specialist inputs, preserves non-destructive continuity boundaries, restores the prior tmux session name by default when available, and fails clearly if a live owner or occupied prior tmux session blocks the restart.

### Fixed

- **Gateway notifier compaction is one-shot per eligibility stretch**: when `pre_notification_context_action=compact` is enabled, the mail notifier now remembers which currently eligible messages already triggered successful compaction and avoids re-running compaction on every later poll while those same messages remain eligible. Repeated wake-up prompts may still occur, but they no longer imply repeated compaction for unchanged mail.
- **Pairwise-v3 preparation mail requires notifier readiness first**: explicit `operator_preparation_wave` guidance now makes gateway mail-notifier setup a hard pre-mail gate before standalone preparation mail is sent to targeted participants, closing the gap between pairwise-v3 initialization guidance and the gateway notifier contract.

### Notes

- This release bumps the patch segment for the stopped reuse-home restart contract, pairwise-v3 template-bundle guidance, and the notifier compaction safety fix.
- The `gh release create v0.8.2` event triggers both `pypi-release.yml` (PyPI publish via OIDC trusted publishing) and `docs.yml` (GitHub Pages deploy from the release tag).

## [0.8.1] - 2026-04-21

### Changed

- **BREAKING (pairwise-v3 only): memo-first `initialize` and compact `start`**: `houmao-agent-loop-pairwise-v3` now materializes participant guidance (organization rules, workspace posture, goals, local obligations) directly into agents' memos instead of writing durable prestart pages, and `start` becomes a compact trigger that tells the designated master to read its memo and begin work — no durable start-charter page, no explicit `accepted`/`rejected` reply required, mail-backed kickoff by default. `initialize` may launch missing participants from provided launch profiles before mail-capability checks, and fails closed when any required participant lacks email/mailbox support. Operators using the previous v3 `start` contract must adopt the new memo-first initialize flow. Other loop skills (`houmao-agent-loop-pairwise`, `houmao-agent-loop-pairwise-v2`, `houmao-agent-loop-generic`) are unaffected.

### Documentation

- **README and docs index surface 0.8.0 capabilities**: `README.md` §4 Agent Loop table now lists all four loop skills with `houmao-agent-loop-pairwise-v3` included, the System Skills table gains a pairwise-v3 row, and the auto-install paragraph names all three pairwise variants. `docs/index.md` Subsystems and Run-phase pointers now name gateway control-intent coalescing, the mail-notifier context-recovery policy, the lifecycle-aware registry record states, and the reuse-home / stop-relaunch run-phase flow, linking into the existing reference pages without a release-note section.

## [0.8.0] - 2026-04-21

### Added

- **Lifecycle-aware managed agent registry**: registry records for tmux-backed managed agents now track full lifecycle state (`active`, `stopped`, `relaunching`, `retired`). Stopping a relaunchable agent transitions its record to `stopped` instead of deleting it, enabling true stop-and-relaunch workflows. Cleanup destructively removes stopped runtime artifacts. Operations on stopped records surface actionable guidance. Registry schema bumped to v3.
- **Reuse-home fresh launch mode**: `houmao-mgr agents launch` gains a `--reuse-home fresh` mode that reuses the existing brain home without rebuilding it, enabling fast agent restarts that preserve the home layout while resetting the session state.
- **Source-aware project asset registry**: project catalog now tracks the source of each registered asset (specialist, launch profile, skill). `houmao-mgr project` commands gain source-aware filtering and display. Project catalog schema bumped to v15. Includes a `migrate` sub-command for upgrading existing catalogs.
- **Gateway control request coalescing**: the gateway now coalesces multiple rapid control requests into a single dispatch to prevent prompt flooding when several control signals arrive in quick succession.
- **Mail notifier context recovery policy**: the gateway mail notifier gains a configurable context recovery policy controlling how the notifier handles degraded or compact-error TUI states before delivering mail. Policy can be set via `houmao-mgr agents gateway` and launch profiles.
- **Pairwise v3 workspace-aware loop skill**: new `houmao-agent-loop-pairwise-v3` system skill adds full workspace-contract support to pairwise loop authoring and operation, with structured plan templates, delegation policy, and run-charter reference pages.
- **Pairwise v2 recover-and-continue guidance**: `houmao-agent-loop-pairwise-v2` skill gains an explicit `recover-and-continue` operating subskill for handling stalled or failed loop runs without losing run state.

### Fixed

- **Launch-profile lane ownership enforced**: `houmao-mgr project easy` and `houmao-mgr project launch-profiles` now reject operations that would create or update a launch profile to own components from a different lane, preventing silent cross-lane ownership conflicts.
- **Task reminders explicit in managed prompt header**: the task-reminder section of the managed prompt header is now always injected as an explicit inline reminder rather than relying on implicit context, ensuring agents follow active task constraints across prompt turns.

## [0.7.3] - 2026-04-19

### Added

- **Permanent tmux-backed registry leases**: live agent registry entries for tmux-backed managed agents now use a 100-year TTL instead of a short expiry window. `houmao-mgr agents list` will no longer drop still-running tmux sessions from the registry (fixes #20).
- **LLM Wiki search skill**: new `houmao-utils-llm-wiki` search sub-skill lets managed agents query wiki content directly.
- **Relaunch chat continuation**: agents can now resume the previous chat session on relaunch via the new `relaunch_chat_session` launch-profile setting; supported modes are `new`, `tool_last_or_new`, and `exact`.

### Fixed

- **Codex TUI readiness stuck in `unknown` after compact error**: three-part fix — Codex context stays promptable after a degraded/compact error state, prompt-edge errors no longer falsely report success, and the Codex TUI error readiness detector is now hardened with improved signal profiles. The mail notifier will correctly resume delivery after the agent returns to an interactive prompt (fixes #19).
- **Mailbox SQLite attach limit**: the filesystem mailbox transport no longer exhausts the SQLite `ATTACH` limit when many agents share a single process.

## [0.7.2] - 2026-04-19

### Added

- **Gateway mail notifier appendix text**: the gateway mail notifier PUT and status models gain an `appendix_text` field. Operators can supply runtime-specific guidance that is appended to every notifier prompt turn.
- **Launch profile gateway mail notifier appendix**: launch profiles can carry a `gateway_mail_notifier_appendix` content ref, providing default appendix text injected into the gateway mail notifier at agent launch time.
- **Launch profile relaunch chat session control**: launch profiles gain a `relaunch_chat_session` setting for controlling chat-session behavior when an agent is relaunched.

### Changed

- **Gateway mail notifier prompt compaction**: notifier prompt templates are now significantly more compact, replacing verbose endpoint lists with a condensed API summary line.
- **Tool-specific TUI reset prompts**: the gateway now selects the correct TUI context-reset command per tool (e.g. `/new` for Codex, `/clear` for others) instead of always sending `/clear`.
- **Project catalog schema bumped to 14**: catalog schema updated to store the new launch profile fields.

## [0.7.1] - 2026-04-17

### Fixed

- **Memo-cue prompt strengthened**: the managed prompt header memo-cue section now explicitly instructs agents to read the memo before planning or acting at every prompt turn, after compaction, and after context clears. Added clear usage rules: memo is for concise working rules and standing constraints only — not a log, journal, or scratchpad — with long details delegated to `pages/` and updates gated on explicit operator instruction.

## [0.7.0] - 2026-04-17

### Added

- **Agent memory commands**: `houmao-mgr agents memory` command family gives every managed agent an operator-addressable memory root with `path`, `memo show/set`, `tree`, `read`, `write`, `append`, `delete`, and `clear` sub-commands. Per-agent memory resolves to `<project-root>/.houmao/memory/agents/<agent-id>/` by default with a flat free-form layout centered on `houmao-memo.md` and an optional `pages/` directory.
- **`houmao-memory-mgr` system skill**: packaged skill gives managed agents a first-class interface for reading and writing their own memory root — free-form memo file, page files, and page link resolution — without operator intervention.
- **Memo-cue section in managed prompt header**: the Houmao-owned prompt header gains a sixth independently controllable section, `memo-cue`, enabled by default. It points the agent at the resolved absolute `houmao-memo.md` path at the start of every prompt turn.
- **Launch profile memo seeds**: launch profiles can carry `memo_seeds` — policy-driven memo-file seed entries materialized into the agent's memory root at launch time. Policies use unconditional replace semantics.
- **Mail-notifier notification mode**: gateway mail-notifier gains a `notification_mode` setting — `any_inbox` (default) and `unread_only` (wake only for unread unarchived inbox mail).
- **Mailbox answered-archive lifecycle**: answered messages are moved to an `answered/` archive lane in the filesystem mailbox.
- **Copilot system skill installs**: GitHub Copilot CLI is now a supported system-skill install target alongside Claude, Codex, and Gemini.
- **Multi-tool system skill installs**: `houmao-mgr system-skills install` accepts comma-separated `--tool` values (e.g. `--tool claude,codex,gemini`) to install into multiple tool homes in a single command.
- **System skills uninstall command**: `houmao-mgr system-skills uninstall` removes previously installed skills from tool homes, with `--tool` filtering and `--dry-run` preview.
- **LLM Wiki utility system skill**: new `houmao-utils-llm-wiki` packaged system skill provides a complete wiki authoring toolkit — article scaffolding, schema validation, lint, audit review, and an interactive web viewer.
- **Workspace manager utility system skill**: new `houmao-utils-workspace-mgr` packaged system skill provides in-repo and out-of-repo workspace management subskills for managed agents.
- **Per-tool credential kinds reference pages**: `houmao-specialist-mgr` and `houmao-credential-mgr` system skills gain dedicated credential-kinds reference pages for Claude, Codex, and Gemini.
- **Writer team example and touring welcome**: new `examples/writer-team/` multi-agent example and an updated `houmao-touring` skill welcome branch.

### Changed

- **Unified memory directory layout**: `HOUMAO_AGENT_STATE_DIR`, `HOUMAO_AGENT_MEMO_FILE` and related env vars replace the retired `HOUMAO_JOB_DIR` and `HOUMAO_MEMORY_DIR`. The `memory/` subdirectory now appears in the `.houmao/` project overlay layout.
- **Simplified system skill reinstall**: reinstalling over existing skills uses straightforward replace semantics; no separate overwrite flags needed.
- **Consolidated system skill install sets**: system skill catalog reorganized into simplified install sets, reducing per-tool skill fragmentation.
- **Clarified system skill projection output**: install and uninstall commands emit structured, human-readable projection summaries.
- **Revised in-repo workspace mutation model**: the `houmao-utils-workspace-mgr` in-repo workspace subskill gains clearer mutation-scope guidance and expanded safety rules.
- **Removed source migration paths**: in-memory manifest upgrade logic for schema versions 1–3 removed; the runtime now requires `schema_version=4` exclusively. Legacy brain homes must be rebuilt.
- **Removed GitHub skill mirrors**: the mirrored GitHub skill files that duplicated packaged system skills are removed; the canonical source is the packaged skill tree.
- **Compatibility profile bootstrap hidden**: the legacy compatibility profile bootstrap path is no longer surfaced in default flows.
- **Docs and README updated**: architecture overview diagram updated to schema_version 4, mailbox answered state documented, writer-team cross-referenced from loop authoring guide and README.

### Fixed

- **Stopped agent cleanup targets recovered**: `houmao-mgr cleanup` and `houmao-server` agent API now correctly resolve and clean up agents in stopped state.
- **Proxy env bypassed for gateway attach**: gateway HTTP client strips proxy-related environment variables during attach and status calls, preventing connection failures behind corporate proxies.
- **Memo seed policies scoped to represented components**: memo seed policies apply only to the components the launch profile actually represents.

## [0.6.6] - 2026-04-14

### Changed

- **Operator-origin reply policy defaults to `operator_mailbox`**: `houmao-mgr agents mail post`, the gateway `POST /v1/mail/post` route, and the low-level `operator_origin_headers()` helper now default to `reply_policy=operator_mailbox` so replies route back to the reserved operator mailbox. Use `reply_policy=none` explicitly when a one-way operator note is intended.
- **Reply hardening in email processing skill**: `houmao-process-emails-via-gateway` now includes reply-hardening guidance with one-off gateway reminders that guard required replies against stalls or interrupts, including a prompt template and guardrails for duplicate-reply prevention.
- **Touring skill advanced-usage branch**: `houmao-touring` gains an `advanced-usage` branch for pairwise agent-loop creation guidance, routing users to `houmao-agent-loop-pairwise` or `houmao-agent-loop-pairwise-v2` with explicit skill-selection boundaries.

## [0.6.5] - 2026-04-13

### Added

- **Mailbox `clear-messages` command**: `houmao-mgr mailbox clear-messages` (and `project mailbox clear-messages`) clears delivered filesystem mail, message projections, mailbox-local message/thread state, and managed-copy attachments while preserving mailbox registrations and account directories. Supports `--dry-run` preview and `--yes` for non-interactive confirmation.
- **Mailbox `export` command**: `houmao-mgr mailbox export` (and `project mailbox export`) exports selected mailbox accounts and indexed messages into a portable archive directory with `manifest.json`, canonical messages, account metadata, and managed-copy attachments. Requires `--output-dir` plus explicit account scope (`--all-accounts` or `--address`). Default `--symlink-mode materialize` writes regular files with no symlinks.
- **`houmao-mailbox-mgr` system skill updated**: skill actions now cover `clear-messages` and `export` verbs alongside existing mailbox lifecycle operations.

## [0.6.4] - 2026-04-13

### Added

- **Final stable-active recovery**: new 20-second recovery path that clears stuck active TUI posture when raw evidence and published state stop changing while independent parser evidence confirms idle/freeform prompt-ready state, complementing the existing 5-second stale-active recovery for broader false-positive correction.
- **`--gateway-tui-final-stable-active-recovery-seconds`** CLI flag for tuning the final recovery window at attach and launch time.

### Changed

- **Simplified Claude Code activity detection**: replaced fragile text-matching patterns (`THINKING_PATTERNS`, `ACTIVE_TOOL_PATTERNS`) with spinner-line regex for more reliable activity detection.

## [0.6.3] - 2026-04-13

Release superseded by 0.6.4 (missing changelog update).

## [0.6.2] - 2026-04-12

### Fixed

- **Claude model selection via CLI args**: pass Claude model name and reasoning effort through CLI arguments (`--model`, `--reasoning-effort`) on launch instead of relying solely on environment variables, matching the Codex CLI override pattern.

## [0.6.1] - 2026-04-12

### Fixed

- **Claude Code stale scrollback active-state detection**: fixed false-positive active state when scrollback contained stale tool-use patterns but the visible surface showed idle.

### Added

- **Gateway TUI tracking timings**: expose gateway-owned TUI tracking timing metadata through `houmao-mgr agents gateway tui state`, the managed-agent API, and the `houmao-server` pair surface.
- **Easy instance launch `--gateway-tui-tracking` flag**: opt into gateway TUI state tracking at launch time through `project easy instance launch`.

### Changed

- **Foreground gateway skill guidance clarified**: system skill action docs for `houmao-agent-gateway`, `houmao-agent-instance`, `houmao-specialist-mgr`, `houmao-touring`, and `houmao-adv-usage-pattern` now clarify foreground gateway lifecycle expectations.
- **Specs synced**: updated OpenSpec specs for TUI state tracking, signal profiles, gateway, system skills, and easy CLI surfaces.

## [0.6.0] - 2026-04-12

### Added

- **Per-section managed-header policy**: the managed prompt header now has five independently controllable sections (`identity`, `houmao-runtime-guidance`, `automation-notice`, `task-reminder`, `mail-ack`) with per-section defaults, stored profile policy, and one-shot CLI overrides via `--managed-header-section SECTION=enabled|disabled`.
- **Easy specialist patch command** (`project easy specialist set`): patch an existing specialist's prompt, skills, setup, credential, model, reasoning level, prompt mode, and env without recreating it.
- **Codex CLI config override preference layer**: Houmao-managed Codex launches now pass final `-c` override arguments for model, reasoning effort, provider selection, and unattended posture so project-local `.codex/config.toml` cannot override Houmao-resolved preferences.
- **Internals graph tools** (`houmao-mgr internals graph`): NetworkX-backed graph helpers for loop plan authoring, structural analysis, packet validation, slicing, and Mermaid rendering.
- **Pairwise-v2 routing packets**: prestart routing-packet model for `houmao-agent-loop-pairwise-v2` with `initialize` strategy support.
- **Generic loop planner skill** (`houmao-agent-loop-generic`): decompose generic multi-agent loop graphs into typed pairwise and relay components.
- **Mailbox preferred in pairwise loop skill**: `houmao-agent-loop-pairwise` now states mailbox as the preferred communication channel and requires gateway mail-notifier preflight (interval 5s default) before start.

### Changed

- **Launch profile workflows improved**: expanded easy profile and explicit launch profile editing surfaces with full patch-preserving `set` commands and clear flags.
- **Codex reasoning ladder revised**: current Codex coding models (`gpt-5.4`, `gpt-5.3-codex`, `gpt-5.2-codex`) use `1=low`, `2=medium`, `3=high`, `4=xhigh`; `minimal` projected only when the model ladder explicitly includes it.
- **README and docs updated**: managed-header section architecture, specialist set verb, Codex CLI override hook, and loop authoring guide all reflected across README, getting-started guides, CLI reference, and system-skills overview.
- **Agent-driven workflow positioned as recommended**: README Step 1 leads with system-skills install and agent-driven conversation.

### Notes

- This release bumps the minor segment for the per-section managed-header policy, the new specialist set command, the Codex override preference layer, the graph tools, and the generic loop planner skill.

## [0.5.1] - 2026-04-10

### Added

- **`houmao-agent-loop-pairwise-v2` system skill**: enriched versioned pairwise loop workflow skill with `initialize`, `peek`, `ping`, `pause`, `resume`, `stop`, and `hard-kill` lifecycle verbs, split out from the stable `houmao-agent-loop-pairwise` skill which now retains only the `plan` + `start` / `status` / `stop` surface. Both skills are included in the `user-control` set and auto-installed into managed homes.
- **`readme-structure` spec**: new OpenSpec main spec tracking the README section layout and specialist-first onboarding ordering requirements.

### Changed

- **README rewritten for specialist-first workflow**: the README now leads with system-skills install (step 0), project init (step 1), and specialist creation/launch (step 2) as the primary onboarding path. A new Agent Loop section (step 3) showcases pairwise multi-agent coordination with a real story-writing example (3 specialists, per-chapter pipeline, mermaid control graph, produced artifacts). `agents join` is repositioned as a secondary lightweight/ad-hoc path (step 4). The intro is condensed from four subsections to two. Section ordering follows: Quick Start, Typical Use Cases, System Skills, Subsystems, Runnable Demos, CLI Entry Points, Full Docs, Development.
- **Stable pairwise loop skill simplified**: `houmao-agent-loop-pairwise` is trimmed to three operating pages (`start`, `status`, `stop`) and compact references/templates, with enriched lifecycle verbs moved to the new v2 skill.
- **System skills catalog updated**: `catalog.toml` now declares both `houmao-agent-loop-pairwise` and `houmao-agent-loop-pairwise-v2` in the `user-control` set. Docs and README system-skills tables updated to reflect the split.

### Notes

- The `gh release create v0.5.1` event triggers both `pypi-release.yml` (PyPI publish via OIDC trusted publishing) and `docs.yml` (GitHub Pages deploy from the release tag).

## [0.5.0] - 2026-04-09

### Added

- **Dedicated `credentials` CLI command group**: `houmao-mgr` now exposes a top-level `credentials` family alongside `admin`, `agents`, `brains`, `mailbox`, `project`, `server`, and `system-skills`. The family ships `claude`, `codex`, and `gemini` subcommands with the full `list`, `get`, `add`, `set`, `remove`, and `rename` CRUD verbs and uses `--agent-def-dir <path>` to target plain agent-definition directories outside any project overlay. The project-scoped `houmao-mgr project credentials <tool> ...` wrapper remains the preferred entry point when an active project overlay is present and shares the same semantics. Documented in the refreshed [houmao-mgr CLI reference](docs/reference/cli/houmao-mgr.md) and surfaced from the docs landing page; the `houmao-credential-mgr` system skill was rewired to route through this new surface.
- **Headless execution overrides on prompt surfaces**: `houmao-mgr agents prompt`, `houmao-mgr agents turn submit`, and `houmao-mgr agents gateway prompt` now accept `--model TEXT` and `--reasoning-level INTEGER` (normalized `1..10`) as request-scoped overrides. The overrides apply only to the submitted prompt/turn/gateway request and never mutate launch profiles, recipes, specialists, manifests, or stored easy profiles. Partial overrides (e.g., `--reasoning-level` alone) merge with launch-resolved model defaults through the shared headless resolution helper. Supplying either flag against a TUI-backed target is rejected explicitly rather than silently dropped. The same request-scoped `execution.model` payload is documented for the managed-agent HTTP routes (`POST /houmao/agents/{agent_ref}/turns`, `/gateway/control/prompt`, `/gateway/requests`) and for the direct gateway routes (`POST /v1/control/prompt`, `POST /v1/requests` for `submit_prompt`).
- **`houmao-agent-loop-pairwise` system skill**: a new packaged Houmao-owned skill for authoring and operating pairwise driver-worker edge loops. Pairs with the existing `pairwise-edge-loop-via-gateway-and-mailbox.md` advanced-usage pattern doc and brings the packaged catalog to thirteen skills.
- **`houmao-agent-loop-relay` system skill**: a second new packaged Houmao-owned skill for authoring and operating forward relay loops across multiple live-gateway agents. Pairs with the existing `relay-loop-via-gateway-and-mailbox.md` pattern doc and brings the packaged catalog to fourteen skills.

### Changed

- **Auth bundle decoupled from launch identity**: the auth profile, credential bundle, and launch identity surfaces were separated so credential management is no longer coupled to launch-time identity selection. `BrainBuilder`, the project catalog, and the `houmao-mgr project ...` command surface were resynced so credential CRUD, auth-profile rename, and `project easy specialist create` lanes route through the dedicated credential interface. The `houmao-credential-mgr`, `houmao-specialist-mgr`, and `houmao-agent-definition` packaged skill action docs were updated to match.
- **Documentation refresh for the catalog growth and new CLI surfaces**: README, `docs/getting-started/system-skills-overview.md`, `docs/reference/cli/houmao-mgr.md`, `docs/index.md`, and the operator-facing reference pages were resynced so the system-skills table enumerates every entry under `catalog.toml` (now fourteen), so the auto-install diagram and per-set expansion reflect the resolved `managed_launch_sets`/`managed_join_sets`/`cli_default_sets` contents instead of frozen counts, and so the `agents prompt`, `agents turn submit`, and `agents gateway prompt` rows explicitly document the new headless overrides and TUI-target rejection.

### Fixed

- **Codex stale active TUI tracking**: the Codex TUI tracker now recovers from a stale `active` state instead of staying stuck after the worker has gone idle. Adds a recovery path through `src/houmao/server/tui/tracking.py`, profile/signal updates under `src/houmao/shared_tui_tracking/apps/codex_tui/`, regression fixtures, and unit tests in `tests/unit/server/test_tui_parser_and_tracking.py` and `tests/unit/shared_tui_tracking/test_codex_tui_session.py`.
- **TUI interrupt always sends escape**: the interrupt path now always emits an escape key when interrupting a TUI-backed agent, replacing the prior conditional path that occasionally left the TUI in an unrecoverable focused-input state.
- **Mail-notifier source link in mkdocs strict build**: corrected the `gateway-mail-notifier` reference page link depth so the docs site builds cleanly under `mkdocs build --strict`.

### Notes

- This release bumps the minor segment because of the new top-level `credentials` CLI command group, the new headless execution override flags on three prompt surfaces, the auth/identity decoupling refactor, and the two new packaged loop system skills (`houmao-agent-loop-pairwise`, `houmao-agent-loop-relay`).
- The `gh release create v0.5.0` event triggers both `pypi-release.yml` (PyPI publish via OIDC trusted publishing) and `docs.yml` (GitHub Pages deploy from the release tag).

## [0.4.2] - 2026-04-09

### Added

- **Gateway reminders CLI**: `houmao-mgr agents gateway reminders` now exposes the live gateway ranked reminder surface end-to-end as `list`, `get`, `create`, `update`, `pause`, `resume`, and `delete` subcommands, routed through the local pair-server gateway proxy on both `houmao-server` and `houmao-passive-server`. Documented in the refreshed [agents-gateway CLI reference](docs/reference/cli/agents-gateway.md), in the gateway reminders operations page, and in the `houmao-agent-gateway` system skill.
- **Managed agent memory directories**: managed launches now project a per-agent memory directory under the runtime home and expose it through `HOUMAO_MEMORY_DIR`. The directory is recorded in the session manifest, surfaced via `houmao-mgr agents` listings, cleaned up by `admin cleanup`, and documented in the new [Managed memory directories](docs/getting-started/managed-memory-dirs.md) guide and updated agents-and-runtime reference. Specs: `agent-memory-dir`, plus updates to `brain-launch-runtime`, `houmao-mgr-agents-launch`, `houmao-mgr-agents-join`, and `houmao-mgr-project-easy-cli`.
- **Launch-time system prompt appendix**: every managed launch can now carry a Houmao-owned system-prompt appendix appended after the standard managed-launch header. The appendix copy lives under `managed_prompt_header.py`, is exposed through the run-phase managed-prompt-header reference, and is recorded against the launch plan so reruns and `agents join` see the same effective prompt.
- **`houmao-touring` system skill**: a new packaged manual guided-tour skill that inspects current Houmao state, explains the posture in plain language, and routes work into the appropriate maintained Houmao skill. Brings the packaged catalog to **twelve** skills.
- **Pairwise driver-worker edge-loop pattern**: the `houmao-adv-usage-pattern` skill gains a second supported pattern at `patterns/pairwise-edge-loop-via-gateway-and-mailbox.md` for delegation rounds where each edge closes locally between exactly two agents. The `SKILL.md` chooser now distinguishes it from the existing forward relay-loop pattern.
- **Forward relay-loop pattern**: the `houmao-adv-usage-pattern` skill also ships the supported relay-loop pattern at `patterns/relay-loop-via-gateway-and-mailbox.md` for multi-agent loops where work can transit across additional live-gateway agents before a downstream egress returns the final result to a more distant origin.
- **Passive-server gateway proxy**: `houmao-passive-server` and `houmao-server` both expose a uniform pair-server gateway proxy surface (`pair_client.py`, `service.py`, `app.py`) used by the new gateway reminders CLI; documented in the new `passive-server-gateway-proxy` spec.

### Changed

- **System skills install internals**: `houmao-mgr system-skills install` and the underlying `system_skills.py` projection layer were resynced so renamed packaged identifiers, the new `houmao-touring` skill, the new advanced-usage pattern files, and the gateway-reminders skill updates project consistently into managed and external tool homes. CLI reference docs (`system-skills.md`, `houmao-mgr.md`) were refreshed alongside the changes.
- **Gateway-first mailbox runtime support**: `mailbox_runtime_support.py`, `runtime_artifacts.py`, and the project-aware command surface picked up the memory-dir wiring, the prompt-appendix wiring, and the gateway-reminders manifest fields so existing managed-agent operations and `admin cleanup` continue to behave correctly across the new launch-time inputs.

### Fixed

- **Codex bootstrap migrates the `model` key**: `_ensure_codex_model_migration_state` now rewrites the runtime config `model` key to `gpt-5.4` when the existing value is the migration source `gpt-5.3-codex`, instead of only recording a `notice.model_migrations` entry. Unattended Codex launches no longer keep invoking the deprecated model after bootstrap. Backed by the existing `tests/unit/agents/realm_controller/test_codex_bootstrap.py` cases that have always expected this behavior.
- **System skills install + CLI startup backports**: a backport sweep on `houmao-mgr system-skills install` and the CLI startup path repairs handling of the renamed packaged identifiers and the new pattern/skill assets, paired with refreshed `system-skills` and `houmao-mgr` reference pages.

### Notes

- This is a patch release on top of `v0.4.1`. It bundles the new gateway reminders CLI, managed memory directories, launch-time prompt appendix, the `houmao-touring` skill, the two `houmao-adv-usage-pattern` loop patterns, the codex bootstrap migration fix, and the system-skills install backport. The patch label is kept for continuity even though the contents include user-visible feature surfaces.
- The `gh release create v0.4.2` event triggers both `pypi-release.yml` (PyPI publish via OIDC trusted publishing) and `docs.yml` (GitHub Pages deploy from the release tag).

## [0.4.1] - 2026-04-08

### Added

- **Gateway ranked reminders**: the live gateway sidecar now exposes a ranked reminder surface at `/v1/reminders` (replacing the prior `/v1/wakeups` surface) supporting `POST`, `GET`, `GET {id}`, `PUT {id}`, and `DELETE {id}`. Reminders carry a signed `ranking`, optional `paused` state, and either a `prompt` or a raw `send_keys` payload; the gateway selects one effective reminder by ranking and only that one is eligible to dispatch. Documented end-to-end in the new [Gateway Reminders](docs/reference/gateway/operations/reminders.md) operations page and in the protocol contract.
- **Managed launch force takeover modes**: `houmao-mgr agents launch` and `houmao-mgr project easy instance launch` now accept `--force [keep-stale|clean]` to take over an existing live local owner of the resolved managed identity. Bare `--force` means `keep-stale` (stop the predecessor and reuse the predecessor managed home in place); `--force clean` stops the predecessor and removes only predecessor-owned replaceable launch artifacts before rebuilding. Force mode is launch-owned only and is never persisted into stored launch profiles or easy profiles.
- **`houmao-project-mgr` system skill**: a new packaged Houmao-owned system skill for project overlay lifecycle, `.houmao/` layout explanation, project-aware command effects, explicit launch-profile management, and project-scoped easy-instance inspection or stop routing.
- **`houmao-mailbox-mgr` system skill**: a new packaged mailbox-admin skill covering filesystem mailbox root lifecycle, mailbox account lifecycle, structural mailbox inspection, and late filesystem mailbox binding on existing local managed agents.
- **`houmao-adv-usage-pattern` system skill**: a new packaged skill that documents supported advanced multi-skill mailbox and gateway workflow compositions layered on top of the direct-operation skills, starting with self-wakeup through self-mail plus notifier-driven rounds.
- **Operator-origin filesystem mail**: the mailbox subsystem and managed helpers now support operator-origin send for filesystem mailbox transports through `houmao-mgr agents mail post`.

### Changed

- **Managed gateways default to foreground**: `houmao-mgr project easy instance launch` and the matching managed launch flow now default the gateway sidecar to foreground attachment instead of detached background mode.
- **System skill identifiers renamed**: the packaged user-control skills were renamed for consistency — `houmao-create-specialist` → `houmao-specialist-mgr`, `houmao-manage-credentials` → `houmao-credential-mgr`, `houmao-manage-agent-definition` → `houmao-agent-definition`, and `houmao-manage-agent-instance` → `houmao-agent-instance`. The new `houmao-project-mgr`, `houmao-mailbox-mgr`, and `houmao-adv-usage-pattern` skills bring the catalog to **eleven** packaged Houmao-owned skills.
- **Documentation refresh**: `CLAUDE.md`, README, the getting-started guides, and the reference index were resynced for the post-v0.4 state. The duplicative `docs/reference/agents/` subtree was retired in favor of the current `run-phase`, `system-files`, and CLI reference homes. The deprecated `cao_rest` and `houmao_server_rest` backends now carry an unmaintained-deprecation banner where they are still documented.

### Fixed

- **Agent cleanup skips missing artifacts**: `houmao-mgr admin cleanup` no longer fails when a referenced artifact has already been removed by an earlier sweep or by an unrelated operator action.
- **CLI custom renderer payload normalization**: model-name normalization for the CLI custom renderer was tightened so non-standard payloads no longer break headless output rendering.
- **System skill launcher resolution**: the launcher resolution path was tightened so packaged system skills resolve correctly under the renamed identifiers.
- **Stale doc links and skill counts**: corrected a broken `docs/reference/agents/operations/project-aware-operations.md` link in the system-skills overview, refreshed two stale "ten packaged skills" mentions to "eleven", and updated the README `houmao-agent-gateway` row from "schedule wakeups" to "schedule ranked reminders" for consistency with the post-rename gateway surface.

### Notes

- This is a patch release that consolidates several feature commits (gateway reminders, force takeover, three new system skills, default-foreground gateway) plus a small docs cleanup pass on top of `v0.4.0`. The `0.4.1` label was chosen for continuity with the post-`0.4.0` numbering even though the contents include user-visible feature surfaces; future releases that add more breaking surface may bump the minor segment instead.
- The `gh release create v0.4.1` event triggers both `pypi-release.yml` (PyPI publish via OIDC trusted publishing) and `docs.yml` (GitHub Pages deploy from the release tag).

## [0.4.0] - 2026-04-07

### Added

- **Agent launch profiles**: a new reusable, recipe-backed birth-time launch configuration object on `houmao-mgr project agents launch-profiles ...`, plus the matching specialist-backed easy-profile lane on `houmao-mgr project easy profile ...`. Both lanes share one catalog launch-profile family and a shared conceptual model documented in the new launch-profiles guide.
- **Managed launch prompt header**: every managed launch now prepends a short Houmao-owned prompt header by default that identifies the agent as managed, names `houmao-mgr` as the canonical interface, and points the model at supported Houmao workflows. Per-launch `--managed-header` / `--no-managed-header` flags and a stored `managed_header_policy` field on launch profiles control the behavior; documented in the new run-phase reference page.
- **Unified model selection**: `--model` and `--reasoning-level` are now tool-agnostic launch-owned selectors on `agents launch`, `project easy specialist create`, and `project easy instance launch`, with the per-tool resolution handled by the provider mapping.
- **Agent definition / instance / messaging / gateway / email-comms system skills**: six new packaged Houmao-owned system skills bring the catalog to eight: `houmao-manage-agent-definition`, `houmao-manage-agent-instance`, `houmao-agent-messaging`, `houmao-agent-gateway`, `houmao-agent-email-comms` (the unified ordinary mailbox skill), and `houmao-process-emails-via-gateway` (notifier-driven unread-mail rounds). The catalog now ships with a JSON Schema and explicit auto-install set lists.
- **`system-skills install --symlink`**: install packaged skills as directory symlinks to the source roots instead of copied trees, for development homes that should track in-place edits.
- **`agents launch --workdir`**: explicit runtime-cwd override for `agents launch`, `agents join`, and `project easy instance launch`. Source-overlay and runtime-root pinning remain on the launch source project even when `--workdir` points elsewhere.
- **Easy gateway by default**: `project easy instance launch` now requests launch-time gateway attach on loopback by default, with `--no-gateway` and `--gateway-port <port>` as the supported overrides.
- **`houmao-mgr --version`**: root reporting flag that prints the packaged Houmao version and exits successfully without a subcommand.
- **Claude vendor auth lanes**: `project agents tools claude auth` and `project easy specialist create --tool claude` accept directory-based vendor login state via `--config-dir` / `--claude-config-dir`, alongside an optional Claude-official-login fixture smoke check.
- **Managed prompt header reference and system-skills overview guide**: two new documentation pages bridging the README skill catalog and the per-flag CLI reference.
- **GitHub release → docs deploy**: the docs workflow now builds and deploys GitHub Pages from the published release tag, in lockstep with the existing release-driven PyPI publish workflow.

### Changed

- **Agent presets refactored to named resources**: low-level recipes are now administered through `houmao-mgr project agents recipes ...` (with `presets ...` retained as the compatibility alias) and explicit launch profiles through `houmao-mgr project agents launch-profiles ...`. Recipe and launch-profile files live under `agents/presets/<name>.yaml` and `agents/launch-profiles/<name>.yaml`.
- **Specialist skill renamed**: the packaged `houmao-create-specialist` skill is now `houmao-manage-specialist` and covers create, list, get, remove, launch, and stop. The flat layout now mirrors the rest of the system-skills surface.
- **Email-comms skill unified**: the prior split mailbox skill surface is now one `houmao-agent-email-comms` skill for ordinary shared-mailbox operations plus the no-gateway fallback path, paired with `houmao-process-emails-via-gateway` for the round-oriented unread-mail workflow.
- **System-skills install defaults revised**: `agents launch` and `agents join` now auto-install `mailbox-full + user-control + agent-messaging + agent-gateway` (seven skills) into managed homes by default. Explicit `system-skills install` against an external tool home additionally installs `agent-instance` for the full eight-skill CLI default. The CLI-default selection is requested by omitting both `--set` and `--skill`.
- **Gateway and agent management workflows updated**: refreshed gateway sidecar lifecycle, manifest-first discovery, target-tmux-session selectors, and gateway mail-notifier coverage.
- **Documentation refresh**: CLI reference pages, README skill catalog, getting-started overview/quickstart/easy-specialists/launch-profiles, and the run-phase pages were resynced against the post-launch-profiles state. Two new pages added (managed-prompt-header reference, system-skills overview guide).

### Removed

- **BREAKING: `--yolo` removed from `houmao-mgr agents launch` and `project easy instance launch`.** Prompt-mode posture is now controlled exclusively through stored `launch.prompt_mode` (`unattended` or `as_is`) on recipes, specialists, and launch profiles. Existing scripts or tutorials that pass `--yolo` should remove the flag and rely on the recipe-stored prompt mode instead.

### Fixed

- Post-refactor accuracy errors in CLI help text, README, and CLI reference pages were corrected. Stale `--yolo` and pre-rename `houmao-create-specialist` references in documentation were removed or rewritten as historical notes.

### Notes

- This release covers the full set of changes shipped after `v0.2.0`. Internal version bumps `0.3.0`, `0.3.1`, `0.3.2`, and `0.3.3` were never published as public PyPI releases; their changes are folded into this entry.
- The `gh release create v0.4.0` event triggers both `pypi-release.yml` (PyPI publish via OIDC trusted publishing) and `docs.yml` (GitHub Pages deploy from the release tag).

## [0.2.0] - 2026-04-04

### Added

- Project-aware workflows across the main CLI, including richer `houmao-mgr` project commands, project overlay handling, and catalog-backed project state.
- Passive-server discovery, gateway proxying, and headless-management flows for server-backed automation.
- New demo and validation surfaces, including minimal agent launch, single-agent mail wake-up, single-agent gateway wake-up headless, and refreshed shared TUI tracking packs.
- Expanded Gemini support, including unattended launch defaults, easy-demo lanes, and full-permission headless execution.
- GitHub Pages publishing for the docs site and an automated GitHub-release-to-PyPI publication path.

### Changed

- Promoted `houmao-mgr` as the primary lifecycle and project-management CLI surface, with broader runtime, cleanup, mailbox, gateway, and output-rendering support.
- Simplified agent definitions and demo launch flows, while retiring the legacy agent-definition layout and additional `agentsys` compatibility fallbacks.
- Made more operations project-aware, including mailbox and gateway behavior that now resolves against the active project layout instead of older environment-driven conventions.
- Reworked mailbox skill projection so native mailbox/system-skill contracts are part of the current Houmao runtime model.
- Expanded and reorganized the documentation set around getting-started, reference, and developer guides.

### Fixed

- Hardened gateway endpoint discovery, prompt-readiness gating, notifier triggering, and gateway/headless output rendering.
- Clarified and enforced mailbox runtime contracts, including removal of older env-based mailbox assumptions and non-authoritative TUI mail submission paths.
- Tightened credential-fixture hygiene and removed leaked or ambiguous auth-related history and test artifacts.
- Improved headless and resume behavior across Codex, Claude, and Gemini flows, including tmux/session lifecycle handling.

### Notes

- This release includes the full set of changes published after `v0.1.0`, including the release automation needed to publish `v0.2.0`.

## [0.1.0] - 2026-03-27

### Added

- First public Houmao release.
- Initial published package and tagged GitHub release for the Houmao runtime, CLI, docs, and supporting workflows that existed at the public-release baseline.

### Notes

- `v0.1.0` is the initial public reference point for the project changelog.

[0.11.0rc1]: https://github.com/igamenovoer/houmao/compare/v0.10.1...v0.11.0rc1
[0.10.1]: https://github.com/igamenovoer/houmao/compare/v0.10.0...v0.10.1
[0.10.0]: https://github.com/igamenovoer/houmao/compare/v0.9.1...v0.10.0
[0.9.1]: https://github.com/igamenovoer/houmao/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/igamenovoer/houmao/compare/v0.8.3...v0.9.0
[0.8.3]: https://github.com/igamenovoer/houmao/compare/v0.8.2...v0.8.3
[0.8.2]: https://github.com/igamenovoer/houmao/compare/v0.8.1...v0.8.2
[0.8.1]: https://github.com/igamenovoer/houmao/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/igamenovoer/houmao/compare/v0.7.3...v0.8.0
[0.7.3]: https://github.com/igamenovoer/houmao/compare/v0.7.2...v0.7.3
[0.7.2]: https://github.com/igamenovoer/houmao/compare/v0.7.1...v0.7.2
[0.7.1]: https://github.com/igamenovoer/houmao/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/igamenovoer/houmao/compare/v0.6.6...v0.7.0
[0.6.6]: https://github.com/igamenovoer/houmao/compare/v0.6.5...v0.6.6
[0.6.5]: https://github.com/igamenovoer/houmao/compare/v0.6.4...v0.6.5
[0.6.4]: https://github.com/igamenovoer/houmao/compare/v0.6.3...v0.6.4
[0.6.3]: https://github.com/igamenovoer/houmao/compare/v0.6.2...v0.6.3
[0.6.2]: https://github.com/igamenovoer/houmao/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/igamenovoer/houmao/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/igamenovoer/houmao/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/igamenovoer/houmao/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/igamenovoer/houmao/compare/v0.4.2...v0.5.0
[0.4.2]: https://github.com/igamenovoer/houmao/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/igamenovoer/houmao/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/igamenovoer/houmao/compare/v0.2.0...v0.4.0
[0.2.0]: https://github.com/igamenovoer/houmao/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/igamenovoer/houmao/releases/tag/v0.1.0
