# DSH Web Compatibility

This reference tracks the interactive Web implementation in `dsh-02-add-interactive-web-backend`. DSH's interactive posture uses a browser interface under a Houmao-owned local host. Its supervisor terminal provides process/log authority; native control and observation use authenticated structured services.

## Qualified Predecessor

Change `dsh-01-add-acp-headless-backend` completed all 29 tasks and its live DeepSeek acceptance before Web implementation began. Its seven delta specs were synchronized into the main specifications. Normal validation passed all 240 main specs; strict checks identified no introduced warnings.

| Identity | Qualified Value |
| --- | --- |
| Source revision | `39163dd30f703a79079e2d2446545cff3c453738` |
| Native executable/package version | `0.2.2-rc.3` |
| Executable SHA-256 | `36f86742e0c3cc1c3b2dbaa6582ee00b0c37bc4f5a190f7531b5303bf3efb6d9` |
| DeepSeek package-code SHA-256 | `ac0a9f14c56acd12081b12702887fccc5948a07e0a9c9f27128e0d5eff6a088c` |
| Headless full unit baseline | 4,018 passed, 14 skipped |
| Final headless native regression | 17 passed in 98.46 seconds |
| Headless live provider | `deepseek-flash`, Messages, manager surface; tool completion, exact resume, usage, interruption, and two isolated homes passed |

The installed npm metadata does not attest to a source commit. These identities and conformance results qualify the tested build separately from the ACP handshake's placeholder version. [Headless acceptance](dsh-headless-acceptance.md) records the evidence and limits; the Web surface requires its own native, browser/API, accounting, and live acceptance.

## Implementation Status

Web runtime, native authentication/admission, shared-session identity, and actual browser/API coexistence have passed qualification. The [scenario acceptance map](dsh-web-acceptance.md) records all 96 delta scenarios, 84 combined native cases, 4,150 unit passes, and the seven-check real DeepSeek Web smoke. Self-hosted live qualification requires a separately selected compatible deployment/model.

## Launch and Surface Selection

DSH selects `dsh_web` in `web` mode and requires version 0.2.2-rc.1 or later. A Web host uses a private DSH home, an explicit model/provider catalog, a loopback listener, and `--no-open`. Port zero requests an available listener. Houmao records the port that the host binds. The host's tmux session supervises its process and private logs.

Set `native_web_port` in DSH tool parameters to reserve a particular loopback port. Omit it to retain native dynamic port selection.

For fixed startup MCP configuration, declare named HTTP `mcp_servers` and leave `managed_web_mcp` false. Houmao projects those connectors through DSH's native MCP manager, including private header environment references. Confirm connection health and model-visible tools through common-plugin observation before admitting work. This works with unattended permissions. `managed_web_mcp` selects the separate versioned declaration-mount protocol, which still requires its qualified build, standard preset, and explicit publication; changing that flag does not convert startup declarations into published files. Existing skill roots remain available without enabling a versioned skill mount.

An operator-owned container can explicitly set `NATIVE_PROCESS_UID`, `NATIVE_PROCESS_GID`, and `NATIVE_PROCESS_HOME` in its launch environment to run the native DSH child as a non-root user. The controller must be root; native homes are transferred to the selected user and supplementary groups are cleared. Shared ancestor directories above the native home and `native-dispatch` fence retain traverse-only permissions (`0o011`) while controller files keep private owner-only modes. The root controller needs access to its child's process descriptors to prove listener ownership, for example `SYS_PTRACE` inside a private container PID namespace. Managed dispatch uses a read-only group-readable cancellation fence and a minimal identity snapshot; it does not expose the controller's full runtime manifest to the native child. If the native child encounters a filesystem permission error while reading that dispatch fence, the companion reports a secret-free permission refusal distinct from deadline expiration without exposing paths or tokens.

| Field or Control | Web Meaning |
| --- | --- |
| Specialist/recipe `tool: dsh` | Selects the maintained DSH tool and explicit API setup. |
| Profile `defaults.posture.mode` | `web` selects the browser host. An omitted mode uses the DSH project default of `web`. A direct `--mode` overrides the profile for that invocation. |
| Recipe `launch.prompt_mode` / profile `defaults.prompt_mode` | `unattended` requires the maximum native permissions. `as_is` uses the native baseline for omitted permissions. |
| Explicit model/setup metadata | Reuses DSH provider/protocol, context/output capacities, reasoning, and credential-reference validation. No ambient route is substituted. |
| `LaunchPlan.native_surface_kind` | `web`; published `native_surface` carries only verified origin and native session ID. |

After preparing a DSH specialist with its explicit setup, a reusable Web profile can use the maintained CLI:

```bash
houmao-mgr project profile create --name dsh-browser --specialist dsh-specialist --mode web --prompt-mode unattended
houmao-mgr project agents launch --profile dsh-browser --gateway-background --workdir /selected/workdir
```

The fixture workflow prepares that specialist and its private model and credential inputs. The launch profile reference defines profile precedence and storage. [Fixture workflow](../../../scripts/agents/test-fixtures/README.md#dsh-web), [Launch profiles](../../getting-started/launch-profiles.md).

Houmao registers or reuses the native DSH Workspace for the resolved `--workdir`. Before the managed Web session becomes ready, Houmao verifies that the Workspace contains the native session ID recorded in the manifest.

Use `houmao-mgr agents single --agent-id ID start|restart --chat-session-mode exact --chat-session-id SESSION_ID` (`start` from `stopped`, `restart` from `active`) to reopen the recorded conversation in the same Workspace. With `--chat-session-mode new`, `start` or `restart` creates one replacement session in that Workspace and retains the existing conversations as native history. In-place session reset also places its replacement in the same Workspace.

A supported launch establishes ownership of a local DSH host. The manager verifies its saved binding for observation and control. Read-only status, detail, and history preserve a stopped or cold native host.

Public Web surface metadata contains `kind: web`, a token-free `origin`, and the exact `native_session_id` (prepared `create`d sessions report `native_surface = null` until first `start`). Process supervision metadata remains separate. A logical runtime identity survives `rebuild`, `start`, and `restart`, but the host and agent incarnation change. Stale credentials or incarnation tokens cannot authorize the replacement.

Use the recorded managed ID for `houmao-mgr agents single --agent-id ID state` and `gateway status`. A managed agent with an unavailable gateway reports saved evidence until `agents single --agent-id ID restart`.

## Browser Entry and Exact Session Selection

Select **Open agent Web UI** on the owner-local gateway dashboard or open its `/v1/web/enter` URL. With an empty admin roster, the gateway redirects the browser to DSH after verifying the live host, session, and Workspace membership. With enrolled admins, the gateway shows the interactive sign-in page. The manager's `gateway web-entry` command also issues a one-time link under the live roster policy. DSH exchanges its native launch token for an HttpOnly browser cookie. The page selects the managed conversation and clears the handoff marker from the URL. [Gateway Access](../gateway/operations/access.md#open-a-live-web-agent)

The managed conversation opens in the Workspace for the configured workdir, including before its first turn. You can browse other conversations after entry. Reload restores the browser's selection, while Houmao prompts and mail notifications still go to the session recorded in the manifest. To return to that conversation, open the managed Web entry again.

Houmao obtains a separate API Peer using `/connect` with `interactions=none`, then owns that peer's WebSocket and cookie lifecycle. It never reuses the browser cookie. Closing or revoking the API connection must leave the browser usable; a browser answering a native question must not be competed with by the API observer. A new API connection can inspect state and receipts before the operator chooses another mutation. The [native control reference](dsh-web-control.md) defines the versioned client and receipt contract.

## Admission and Shared Activity

Native DSH normally accepts browser queueing and steering. Houmao adds conditional admission at the final native handoff, after asynchronous preparation. A fresh observation is useful evidence; the synchronous native check remains the authority. An ordinary `ready_only` delivery requires the intended live host and agent, a valid caller lifetime and deadline, true idle execution with no maintenance, an empty inbox, and no blocked interaction. Human input arriving during preparation can therefore refuse the programmatic attempt without leaving delayed work behind.

| Policy | Intended Use | Native Handoff |
| --- | --- | --- |
| `ready_only` | Ordinary prompts, mail reminders, and plugin delivery | Requires true idle, no maintenance, empty inbox, and no blocked interaction. |
| `if_no_pending` | Explicit operator queueing | May insert while busy when the inbox is empty and unblocked. |
| `always` | Explicit operator queueing or steering | Bypasses busy/inbox checks while preserving ownership, authentication, availability, deadline, lifetime, and incarnation checks. |

An insertion acknowledgement proves that native input was admitted. It does not prove a turn started or finished. Input and turn receipts correlate the operation with native claims; shared state separately shows browser-origin turns, queued input, interaction waits, maintenance, and terminal outcomes. Unsubmitted browser drafts remain local and never become fabricated native pending-input or typing state.

Automation defaults to `unattended` and requires sandbox mode `danger-full-access` and approval policy `never`. To present native escalation requests in the browser, select `as_is`, set `permissions.approval: ask`, and choose a sandbox boundary such as `permissions.sandbox: workspace-write`. The API uses `interactions=none` in both modes, leaving the browser to answer human interactions. A blocked question or approval request remains visible and refuses ordinary programmatic delivery. [DSH permission fields](dsh-headless.md#startup-permissions-and-prompt-provenance)

## Turn Timeouts, Live Activity, and Recovery

DSH Web prompt execution defaults to unbounded turn duration (`turn_timeout_seconds = null`, `inactivity_timeout_seconds = null`) while the owned Web Host process and authenticated control channel remain live. Control-plane startup, per-RPC wire calls, pre-handoff admission fences, and post-timeout cancellation settlement (`20s`) remain finite.

Callers can pass explicit positive finite `turn_timeout_seconds` or `inactivity_timeout_seconds` per-prompt overrides through `RuntimeSessionController`, gateway prompt routes, and `houmao-mgr`. Non-positive, boolean, or non-finite values fail validation before native dispatch. During an active turn, the companion maintains bounded in-memory activity metadata (`phase`, `last_activity_at_utc`, `activity_sequence`, `active_tool_count`, `thought_chunks_seen`, and `message_chunks_seen`) from native streaming and session events and returns it on `state` and `receipt` RPC responses without writing token chunks to `native-evidence.jsonl` or `web-receipt.json`. Inactivity accounting resets whenever `activity_sequence` advances and pauses while `active_tool_count > 0` or `phase` is `awaiting_permission` or `cancelling`. Receipt observation uses bounded adaptive polling (`0.1s` to `0.25s`), checks native process liveness, and writes `web-receipt.json` only when material receipt fields change.

When an explicit `turn_timeout_seconds` or `inactivity_timeout_seconds` budget expires on a live host, Houmao captures the active turn boundary, issues native cancellation for that exact operation, and waits up to `20s` for terminal receipt closure. If native cancellation settles within that window, Houmao records `outcome: interrupted` with a structured timeout diagnostic, settles usage accounting, and keeps gateway admission `open`. If cancellation fails to settle in time or the owned host exits, the attempt degrades to `uncertain` without replaying input.

When DSH Web fails to start, Houmao includes a short summary of the supervisor exit record or native log. A structured error from Web control includes its native error code and a short message. Houmao removes launch tokens, API cookies, and resolved provider keys before returning either kind of diagnostic. The raw native log stays in the owned Web home at `houmao-web/<launch-id>/native-private.log` with owner-only permissions.

An explicit operator interruption targets the bound live incarnation and native turn and remains available on a connected verified host even while ordinary prompt admission is `blocked_reconciliation`. Attempt cancellation targets the turn claimed by that attempt. A late cancellation must not interrupt a later human turn. Visible queued input remains part of native state and requires its own deliberate operator decision.

After a lost admission response, an interrupted observer, or a gateway restart, owner-admission reconciliation inspects the verified live host or persisted native receipt store (`houmao-web-receipts.json`) for the exact operation and execution identity via `recover_dsh_web_prompt_result`. Once a verifiable terminal receipt exists, Houmao writes `web-result.json`, settles managed usage accounting, and reopens ordinary admission automatically without replaying the prompt. Host death or agent replacement without a terminal receipt leaves the attempt uncertain; neither condition authorizes an automatic resend or cold activation.

Explicit `start` or `restart` reconciles provably abandoned, unclaimed Houmao input before activating the restored session. It preserves human input, explicitly queued operator input, and claimed history. Recovery refuses when it cannot establish that boundary safely. Inspect state/history and retained private evidence, then choose an explicit lifecycle action.

## Observation and Accounting

Web detail and bounded history come from native state, history, and follow services. Terminal capture and production DOM automation do not provide Web authority. An unreachable or stale native source is unavailable even while the supervising tmux process remains alive. Sequence gaps require a new baseline; repeated events do not become new activity. The [integration reference](dsh-web-integrations.md) describes gateway, plugin, mail, and passive-server projections.

The launch-time companion also supports owner-bound skills/MCP inspection and non-restarting refresh. The [common refresh contract](dsh-web-control.md#common-plugin-observation-and-refresh) defines evidence, external home edits, automatic watchers, native maintenance, broader partial effects, and explicit implementation-version limits. Refresh retains the process and conversation; lifecycle changes use separate `restart` (or `stop` + `project agents rebuild` + `start`).

The DSH journal collector includes verified human-origin turns. Managed input claims determine attribution; waiting for a programmatic result does not own later human work. Mixed managed/human input in one native turn charges that turn once, while a later human turn remains separate. Journal requests supply the actual provider/model and disjoint usage buckets, including a model changed in the browser. Reconnect, gateway restart, and explicit host `start`/`restart` preserve accounting cutoffs and immutable finalized records.

## Qualification Boundaries

Controlled browser/API qualification uses the real identified Web executable, native UI, synthetic credentials, and a loopback model endpoint. Playwright runs through the existing Bun toolchain with headless Chromium; no desktop display or paid account is required. Tests must clear inherited `TMUX` and `TMUX_PANE` and use an explicit private tmux socket or label for every command and cleanup.

The maintained fixture helper reuses the explicit `cloud-api` and `self-hosted` descriptors, model capacities, reasoning metadata, and external credential/run roots. A fresh cloud host needs the selected API route and metadata; it does not need a local model or native auth JSON. Live DeepSeek and self-hosted results are recorded separately. A missing configured self-hosted deployment is `not_run`, and passing headless ACP does not qualify Web.
