# codex-tui-state-tracking Specification

## Purpose
Define the interactive Codex TUI tracked-state profile and signal semantics used by the shared tracked-TUI core.
## Requirements
### Requirement: Codex TUI tracking is limited to the interactive Codex screen surface

The repository SHALL retain the deprecated `codex_tui` raw-screen-text app family strictly for historical replay and `HOUMAO_CODEX_LEGACY_TUI_TRACKING`-forced legacy fallback. It SHALL NOT be used by ordinary Codex `tui` UX (`codex_app_server_tui`), and SHALL NOT model structured Codex modes (`codex_app_server_tui`, `codex_app_server`, or `codex_headless`) through screen-scraping rules.

#### Scenario: Interactive Codex TUI is tracked from raw screen snapshots

- **WHEN** a host replays a historical recorded Codex artifact or captures raw interactive Codex pane snapshots under `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1`
- **THEN** the standalone tracker resolves Codex through the deprecated `codex_tui` tracked-TUI capability and emits a retirement warning
- **AND THEN** state reduction is based on those raw interactive TUI snapshots

#### Scenario: Structured headless Codex modes stay outside tracked-TUI scope

- **WHEN** a repo-owned flow uses a structured Codex control mode (`codex_app_server_tui`, `codex_app_server`, or `codex_headless`) with an upstream machine contract rather than raw interactive screen snapshots
- **THEN** that flow does not require or instantiate the `codex_tui` tracked-TUI capability for its state semantics
- **AND THEN** the tracked-TUI subsystem does not re-model that structured contract through screen-scraping rules

### Requirement: Codex TUI single-snapshot signals come from current visible surface facts
The `codex_tui` profile SHALL derive its single-snapshot facts from the current visible surface only.

#### Scenario: A Codex snapshot reports evidence from the current visible pane

- **GIVEN** the `codex_tui` profile classifies one visible pane capture
- **THEN** it derives snapshot facts from the eligible prompt, activity, and failure evidence in that capture

At minimum, the profile SHALL be able to recognize:
- agent-turn-backed activity rows,
- in-flight tool or command transcript cells,
- blocking operator-interaction overlays,
- exact interruption surfaces,
- steer-resubmission handoff surfaces,
- prompt-adjacent terminal failure surfaces for the current turn, including red error-style blocks and warning-style failure blocks recognized from bounded structure plus essential semantic tokens,
- recoverable degraded chat-context evidence when a prompt-adjacent terminal failure matches the compact/server degraded family through bounded compact/server semantics rather than an exact full-sentence literal,
- live-edge retry or reconnect status surfaces as current active evidence when they match bounded recovery semantics for the current turn, and
- ready-composer posture, including prompt-area `editing_input` semantics derived through a version-selected prompt behavior variant.

Agent-turn-backed activity rows, in-flight tool cells, prompt-adjacent terminal failure evidence, recoverable degraded chat-context evidence, and live-edge retry or reconnect status SHALL be derived from bounded current-turn surface regions near the prompt or live edge rather than from arbitrary historical transcript rows preserved in scrollback above the current turn.

Historical Codex running rows, tool transcript cells, terminal failure blocks, warning rows, or retry text outside those bounded current-turn regions SHALL NOT by themselves produce current single-snapshot active evidence, current-error evidence, `known_failure`, or recoverable degraded chat-context evidence.

Current prompt-adjacent terminal failure evidence SHALL block success settlement for the current turn, but it SHALL NOT by itself force `surface.accepting_input`, `surface.editing_input`, `surface.ready_posture`, or the resulting prompt-ready posture away from the current prompt-area facts.

Recognized warning-style prompt-adjacent terminal failures MAY produce `known_failure` when the selected Codex profile identifies a bounded terminal failure family strong enough to justify that outcome.

Live-edge retry or reconnect status SHALL block success settlement and SHALL count as active-turn evidence while that bounded current-turn recovery surface remains visible.

Recoverable degraded chat-context evidence SHALL remain distinct from prompt readiness, successful completion, and `known_failure`. A snapshot MAY be prompt-ready and also have recoverable degraded chat context.

Prompt-adjacent terminal failures that do not match the compact/server degraded family SHALL NOT produce recoverable degraded chat-context evidence.

Ambient warnings that do not belong to a bounded prompt-adjacent terminal failure block or bounded live-edge retry surface SHALL NOT by themselves produce current-error evidence, `known_failure`, active evidence, or degraded chat-context evidence.

That prompt behavior variant SHALL consume prompt-area snapshot content derived from the raw interactive surface rather than stripped prompt text alone.

The prompt behavior variant MAY use style, layout, text, or other prompt-local evidence to recognize placeholder presentation, and the repository SHALL NOT require one specific prompt-classification mechanism as the stable contract.

If the prompt remains visible but the selected prompt behavior variant cannot confidently distinguish placeholder presentation from real draft input, the `codex_tui` profile SHALL expose `editing_input=unknown` for that current snapshot rather than manufacturing `editing_input=yes` or `editing_input=no`.

The single-snapshot layer SHALL NOT require host parser metadata as input.

#### Scenario: Agent-turn-backed activity row counts as current active evidence
- **WHEN** the current Codex TUI snapshot shows an agent-turn-backed running row or in-flight tool cell for the live latest-turn region
- **THEN** the `codex_tui` profile exposes active-turn evidence from that current surface
- **AND THEN** the shared tracker can classify the current turn as active without requiring a separate host parser contract

#### Scenario: Historical running row outside the live edge does not count as current active evidence
- **WHEN** the tmux-backed Codex snapshot still contains a historical `• Working (... esc to interrupt)` row above the current prompt-ready live region
- **AND WHEN** that historical row is outside the current live latest-turn surface
- **THEN** the `codex_tui` profile does not expose current single-snapshot active evidence from that historical row alone
- **AND THEN** the tracker does not keep the current turn active solely because that stale transcript row remains in scrollback

#### Scenario: Blocking overlay degrades posture without manufacturing a terminal result
- **WHEN** the current Codex TUI snapshot shows an approval modal, request-user-input modal, MCP elicitation, or app-link suggestion overlay
- **THEN** the `codex_tui` profile exposes a blocking interactive surface for that snapshot
- **AND THEN** the shared tracker does not manufacture success, interruption, or known-failure from that overlay alone

#### Scenario: Terminal failure block without known-family evidence blocks success without becoming known-failure
- **WHEN** the current Codex TUI snapshot shows a prompt-adjacent terminal failure block that does not match a recognized known-failure family
- **THEN** the `codex_tui` profile exposes current-error evidence for that current turn
- **AND THEN** the shared tracker blocks success for that turn without emitting `known_failure` from that signal alone

#### Scenario: Warning-style terminal failure near prompt preserves readiness and blocks success
- **WHEN** the current Codex TUI snapshot shows a prompt-adjacent warning-style failure block that matches a recognized bounded terminal-failure family
- **AND WHEN** the current prompt is visible, accepting input, not editing input, and not blocked by an overlay
- **THEN** the `codex_tui` profile preserves prompt-ready surface facts for that snapshot
- **AND THEN** the profile blocks success candidacy for that turn
- **AND THEN** the profile does not require an exact full-sentence warning literal to recognize that failure family

#### Scenario: Live-edge retry status remains active instead of prompt-ready success
- **WHEN** the current Codex TUI snapshot shows a bounded live-edge retry or reconnect status surface for the current turn
- **THEN** the `codex_tui` profile exposes active-turn evidence for that current turn
- **AND THEN** the profile blocks success candidacy while that retry surface remains visible
- **AND THEN** the tracker does not treat that surface as a prompt-ready successful return solely because a prompt line is also visible

#### Scenario: Historical failure or warning outside the bounded current-turn scope does not count
- **WHEN** the tmux-backed Codex snapshot contains an old failure block, warning row, or compact/server-error text in scrollback above the current prompt-ready live region
- **AND WHEN** the bounded prompt-adjacent and live-edge regions do not contain a current failure or retry surface
- **THEN** the `codex_tui` profile does not expose current-error evidence, `known_failure`, active evidence, or recoverable degraded chat-context evidence from that historical text alone
- **AND THEN** the tracker does not block prompt-ready posture solely because a long transcript still shows an old error above the current turn

#### Scenario: Ambient warning does not mutate current turn state
- **WHEN** the current Codex TUI snapshot contains a visible warning row that does not belong to the bounded prompt-adjacent terminal failure block and does not belong to the bounded live-edge retry surface
- **THEN** the `codex_tui` profile does not expose current-error evidence, `known_failure`, or active evidence from that warning alone
- **AND THEN** the tracker preserves the current turn decision from stronger current-turn evidence instead of treating the warning as terminal by default

#### Scenario: Terminal failure without compact or server semantics does not degrade chat context
- **WHEN** the current Codex TUI snapshot shows a prompt-adjacent terminal failure surface that does not match the compact/server degraded family
- **THEN** the `codex_tui` profile does not expose recoverable degraded chat-context evidence
- **AND THEN** gateway policy cannot require a context reset solely from that terminal failure

#### Scenario: Ready composer after terminal failure remains prompt-ready
- **WHEN** the current Codex TUI snapshot shows a prompt-adjacent terminal failure surface and a stable ready composer that accepts input with no draft editing
- **AND WHEN** the current surface has no active-turn evidence or blocking overlay
- **THEN** the `codex_tui` profile preserves prompt-ready surface facts for that snapshot
- **AND THEN** the shared tracker does not report the surface as non-ready solely because the previous visible turn contains an error

#### Scenario: Placeholder presentation does not count as editing
- **WHEN** the selected Codex prompt behavior variant classifies the visible prompt area as placeholder presentation
- **THEN** the `codex_tui` profile reports `editing_input=no`
- **AND THEN** visible placeholder text is not treated as a user draft only because it appears in the prompt area

#### Scenario: Real draft input remains editing even when text matches a known placeholder phrase
- **WHEN** the selected Codex prompt behavior variant classifies the visible prompt area as real user draft input
- **THEN** the `codex_tui` profile reports `editing_input=yes`
- **AND THEN** that result does not depend on whether the stripped draft text happens to equal one previously known placeholder string

#### Scenario: Dynamic placeholder text does not require a stable literal list
- **WHEN** Codex uses different placeholder wording within a supported prompt behavior family
- **THEN** the selected prompt behavior variant can still classify that prompt area as placeholder presentation
- **AND THEN** the `codex_tui` capability does not require the stable tracker contract to enumerate every placeholder literal

#### Scenario: Unrecognized prompt presentation yields unknown editing state
- **WHEN** the selected Codex prompt behavior variant cannot confidently distinguish placeholder presentation from real draft input for the current visible prompt area
- **THEN** the `codex_tui` profile reports `editing_input=unknown`
- **AND THEN** the tracker preserves that ambiguity for drift investigation instead of manufacturing a placeholder or draft conclusion

### Requirement: Prompt-adjacent compact errors are recoverable degraded context
The `codex_tui` profile SHALL classify a current prompt-adjacent compact/server terminal failure surface as recoverable degraded-context evidence rather than mandatory reset evidence.

When the current prompt-adjacent compact/server terminal failure surface is present, the profile SHALL expose current-error evidence for the current turn and SHALL prevent success candidacy for that surface.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

When the current prompt-adjacent compact/server terminal failure surface is present and the current composer facts otherwise indicate prompt readiness, the profile SHALL preserve prompt readiness instead of forcing the input surface to unknown or active solely because of that error.

The profile SHALL derive this compact/server degraded classification from the bounded prompt-adjacent prompt region and from the essential compact/server semantics carried by that failure surface. It SHALL NOT require an exact full-sentence literal to classify the compact/server degraded family.

The profile SHALL NOT classify old compact/server failure text from arbitrary historical scrollback as current degraded-context evidence.

The profile SHALL NOT use a public state name that implies mandatory reset for this recoverable condition.

#### Scenario: Compact or server failure near prompt keeps promptable degraded state
- **WHEN** the current Codex TUI snapshot shows a prompt-adjacent terminal failure surface whose bounded text carries the essential compact/server degraded semantics
- **AND WHEN** the prompt is visible, accepting input, not editing input, not blocked by an overlay, and has no current active-turn evidence
- **THEN** the `codex_tui` profile exposes current-error evidence for the current turn
- **AND THEN** the profile blocks success candidacy for that turn
- **AND THEN** the profile preserves prompt-ready input posture for downstream tracked-state reduction
- **AND THEN** the profile exposes recoverable degraded-context evidence without requiring a context reset

#### Scenario: Historical compact or server failure does not degrade current prompt state
- **WHEN** a Codex TUI snapshot contains an older compact/server failure surface in long scrollback above the current prompt area
- **AND WHEN** the bounded prompt-adjacent region near the current prompt does not contain that compact/server degraded family
- **THEN** the `codex_tui` profile does not expose degraded-context evidence from that historical failure
- **AND THEN** the profile does not expose current-error evidence solely because that historical failure remains visible

#### Scenario: Prompt-adjacent terminal failure without compact or server semantics remains a failure blocker only
- **WHEN** the current Codex TUI snapshot shows a prompt-adjacent terminal failure surface that does not match the compact/server degraded family
- **THEN** the `codex_tui` profile exposes terminal failure evidence for the current turn
- **AND THEN** the profile blocks success candidacy for that turn
- **AND THEN** the profile does not expose recoverable compact/server degraded-context evidence

### Requirement: Codex TUI temporal inference uses a sliding recent-snapshot window
The `codex_tui` profile SHALL be allowed to derive temporal hints from a sliding time window over recent snapshots rather than relying only on adjacent-snapshot comparison.

That temporal inference SHALL support Codex-specific cases where the visible running row may disappear while streamed answer content continues to grow.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The profile SHALL prefer degrading certainty when the recent snapshot window is too sparse or ambiguous rather than manufacturing active or successful turn outcomes from insufficient evidence.

#### Scenario: Hidden status row does not hide an active answering turn
- **WHEN** recent ordered Codex TUI snapshots within the current sliding window show continued latest-turn transcript growth
- **AND WHEN** the visible running row is absent in the newest snapshot
- **THEN** the `codex_tui` profile may still expose temporal active-turn evidence for the shared tracker
- **AND THEN** the tracker does not require a visible running row on every active Codex turn

#### Scenario: Sparse recent window degrades temporal inference
- **WHEN** the recent Codex TUI snapshot window is too sparse or inconsistent to support confident temporal inference
- **THEN** the `codex_tui` profile degrades that temporal evidence rather than manufacturing a stronger lifecycle conclusion
- **AND THEN** the shared tracker may remain in `unknown` posture until stronger evidence appears

### Requirement: Codex TUI success is a stable ready return after prior turn authority
The `codex_tui` profile SHALL treat successful completion as a stable return to ready posture after prior armed turn authority.

That prior armed turn authority MAY come from either an explicit input event or prior stronger active-turn evidence that armed the shared tracker through surface inference.

A visible `Worked for ...` separator MAY contribute supporting evidence, but it SHALL NOT be required for successful completion.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Current overlays, exact interruption surfaces, current prompt-adjacent terminal failure surfaces, or live-edge retry or reconnect status SHALL block success settlement for the current turn.

#### Scenario: Stable ready return settles success without a Worked-for marker
- **WHEN** the current Codex TUI surface returns to a ready composer posture after prior turn authority
- **AND WHEN** that ready posture remains stable for the configured settle window without current blockers
- **THEN** the shared tracker may settle the turn as `success`
- **AND THEN** the `codex_tui` capability does not require a visible `Worked for ...` separator to do so

#### Scenario: Exact interruption overrides ready-return success
- **WHEN** the current Codex TUI surface matches the exact interruption pattern and shows the ready composer again
- **THEN** the shared tracker records `interrupted` for the completed turn
- **AND THEN** the same ready-return surface is not settled as `success`

#### Scenario: Initial idle ready posture does not settle success
- **WHEN** the Codex TUI shows a ready composer posture without prior armed turn authority for the current turn
- **THEN** the shared tracker does not settle that posture as `success`
- **AND THEN** the tracker waits for explicit input or stronger active-turn evidence before treating a later ready return as a completion signal

### Requirement: Codex degraded diagnostics use Codex-scoped error types
When the `codex_tui` profile recognizes a bounded prompt-adjacent compact/server degraded failure surface, it SHALL expose structured degraded-context diagnostic metadata in addition to `chat_context=degraded`.

That diagnostic metadata SHALL identify Codex as the owning CLI tool and SHALL use Codex-scoped degraded error type labels for Codex-specific classifications.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

Codex degraded error type labels SHALL NOT be treated as a shared cross-tool enum. Other CLI tool profiles SHALL NOT reuse Codex labels unless they are explicitly reporting a Codex TUI surface.

The only degraded error type value that MAY be shared across CLI tool profiles is `unknown`.

The `codex_tui` profile SHALL keep deriving these diagnostics only from bounded prompt-adjacent current-turn compact/server error surfaces, not from arbitrary historical scrollback.

#### Scenario: Codex stream-disconnect compact error gets Codex label
- **WHEN** the current Codex TUI prompt-adjacent terminal failure surface reports a remote compact stream-disconnect style failure
- **THEN** the `codex_tui` profile exposes `chat_context=degraded`
- **AND THEN** the degraded diagnostic identifies the owning CLI tool as Codex
- **AND THEN** the degraded error type uses a Codex-scoped label such as `codex_remote_compact_stream_disconnected`

#### Scenario: Codex context-length compact error gets Codex label
- **WHEN** the current Codex TUI prompt-adjacent terminal failure surface reports that compact input exceeds the model context window
- **THEN** the `codex_tui` profile exposes a Codex-owned degraded diagnostic
- **AND THEN** the degraded error type uses a Codex-scoped label such as `codex_remote_compact_context_length_exceeded`

#### Scenario: Codex unsupported parameter compact error gets Codex label
- **WHEN** the current Codex TUI prompt-adjacent terminal failure surface reports an unsupported compact request parameter
- **THEN** the `codex_tui` profile exposes a Codex-owned degraded diagnostic
- **AND THEN** the degraded error type uses a Codex-scoped label such as `codex_remote_compact_unknown_parameter`

#### Scenario: Unclassified Codex compact error uses unknown
- **WHEN** the current Codex TUI prompt-adjacent terminal failure surface matches compact/server degraded semantics but no Codex-specific error type classification applies
- **THEN** the `codex_tui` profile exposes recoverable degraded chat-context evidence
- **AND THEN** the degraded error type is `unknown`

#### Scenario: Historical Codex compact error has no current diagnostic
- **WHEN** a Codex TUI snapshot contains a historical compact/server error above the current prompt-adjacent region
- **AND WHEN** the bounded current prompt-adjacent region has no compact/server degraded failure surface
- **THEN** the `codex_tui` profile does not expose a current Codex degraded diagnostic from the historical text
- **AND THEN** gateway automation cannot select context recovery from that historical text alone

### Requirement: Codex delegated work remains active until the parent turn settles
For a maintained Codex 0.162.x TUI profile, visible multi-agent or collaboration activity SHALL count as current-turn active evidence. A parent turn SHALL remain active while delegated agents are running, waiting on current collaboration work, or reporting current progress, even if the editor frame remains visible.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The tracker SHALL report ready only after delegation activity has settled and the current surface satisfies the normal stable ready-return contract. Missed short-lived delegation frames at lower capture rates SHALL not create an impossible state sequence or a false successful completion before later active evidence.

#### Scenario: Running delegated agents keep the turn active
- **WHEN** the current Codex surface reports one or more delegated agents still running
- **THEN** tracked state remains active
- **AND THEN** the visible editor does not alone make the surface prompt-ready

#### Scenario: Sparse replay remains semantically valid
- **WHEN** a lower-rate replay skips one intermediate delegation transition
- **THEN** the resulting tracked sequence remains consistent with the observed later activity and stable ready return
- **AND THEN** the tracker does not emit an irreversible false terminal result between those observations

### Requirement: Codex current pending-input panes are active-turn evidence
For a maintained Codex 0.162.x TUI profile, a follow-up submitted while a turn is active SHALL be recognized from the queued-echo surface: a composer-style `› <text>` row rendered above the status row, disambiguated by in-flight turn content above the echo. A current queued echo SHALL contribute pending-input and active-turn evidence and SHALL prevent `surface.ready_posture=yes` even when the ordinary status row is hidden.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

A queued echo accompanied by a `Worked for` dock or an interruption notice SHALL be treated as a turn-starting submission, not as pending input for the settled turn. Historical queued-echo text superseded by a later completed assistant response SHALL NOT by itself keep a settled prompt active.

When the queued echo collapses into a folded `+ N lines` expansion affordance, the single-snapshot layer SHALL report no positive pending-input evidence; recovering pending state across the collapse window is a tracker-level memory concern, not a scraping obligation.

#### Scenario: Pending steer does not hide the working row
- **WHEN** a current Codex surface shows a status row followed by a queued `› <text>` echo
- **THEN** the queued echo does not terminate the status-row scan as if it were an assistant response
- **AND THEN** the profile reports the turn as active and non-ready with pending-input evidence

#### Scenario: Pending steer remains busy while status row is hidden
- **WHEN** a current Codex surface shows a queued echo while streamed assistant output is growing and the status row is temporarily hidden
- **THEN** the queued echo independently keeps the current turn active

#### Scenario: Queued echo beside a turn dock is a new turn, not pending input
- **WHEN** a current Codex surface shows a `› <text>` echo together with a `Worked for` dock or interruption notice for the previous turn
- **THEN** the echo marks a turn-starting submission rather than pending input on the settled turn

#### Scenario: Collapsed queue echo has no single-snapshot pending evidence
- **WHEN** the queued echo has collapsed into a `+ N lines (^t to expand)` fold and no other current pending surface is visible
- **THEN** the profile does not report positive pending-input evidence from that snapshot alone
- **AND THEN** the profile does not manufacture pending state that only tracker-side submission memory could honestly provide

#### Scenario: Settled historical pending input does not remain active
- **WHEN** a later completed assistant response and clean current prompt supersede historical queued-echo text
- **THEN** the historical echo alone does not block current ready posture

### Requirement: Codex retry and list-selector activity is bounded to current source-backed surfaces
The Codex tracked-TUI profile SHALL recognize current reconnect activity from the maintained source-backed reconnect status family and SHALL NOT classify arbitrary prose or command descriptions containing `retry` as stream activity.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

The profile SHALL treat a current model or list selector with a selection title or rows and the current list-selection confirmation footer (the 0.162 form `enter select · esc back`) as a blocking overlay. Historical selector titles or footers outside the current bounded interactive region SHALL NOT block a later prompt.

#### Scenario: Reconnect status is active
- **WHEN** the current Codex status surface displays `Reconnecting... 2/5` or the maintained equivalent reconnect status
- **THEN** the profile reports stream-retry active evidence and blocks ready-return success

#### Scenario: Retry prose is not activity
- **WHEN** current visible prose or a slash-command description contains the word `retry`
- **AND WHEN** no current reconnect status surface exists
- **THEN** the profile does not report stream-retry active evidence from that prose

#### Scenario: Model selector blocks prompt readiness
- **WHEN** the current Codex surface shows `Select Model and Effort` and the list-selection confirmation footer
- **THEN** the profile reports a blocking interactive surface
- **AND THEN** it does not classify the selected `› 1.` row as a submit-ready prompt draft

### Requirement: Codex busy evidence checks the status row before transcript prose
For codex versions at or above the support floor, the profile SHALL evaluate the bounded status-row label family (working, compaction, retry, and other maintained status labels) before treating a transcript line as assistant prose that terminates the activity scan. A visible compaction status row SHALL count as current active-turn evidence. Historical status rows in scrollback above the current turn SHALL NOT produce current active evidence.

#### Scenario: Compaction status row reads as busy
- **WHEN** the current Codex pane shows a `Compacting context (Ns • esc to interrupt)` status row at the live edge
- **THEN** the profile exposes active-turn evidence and not-ready posture for that snapshot

#### Scenario: Status label outside the legacy bullet prefixes still counts
- **WHEN** the current Codex status row carries a maintained status label that is not one of the historical hardcoded bullet prefixes
- **THEN** the status-row check still recognizes it as active evidence rather than swallowing the line as assistant prose

### Requirement: Codex lifecycle markers use the 0.162 surface forms
For codex versions at or above the support floor, the turn-completion dock marker SHALL be recognized as `Worked for Ns` text without the legacy box-drawing prefix, and the interruption surface SHALL be recognized by the `Conversation interrupted` prefix scoped to the live edge. An interruption notice SHALL count only when no concurrent status-row activity is visible, so stale scrollback notices do not mask a running turn.

#### Scenario: Worked-for dock marks turn completion
- **WHEN** the current Codex pane shows a `Worked for Ns • HH:MM` dock in the latest-turn region
- **THEN** the profile treats the turn as having completed for success-settlement purposes

#### Scenario: Interrupt notice with idle live edge marks interrupted
- **WHEN** the current Codex pane shows a `Conversation interrupted` notice at the live edge and no status-row activity is visible
- **THEN** the profile exposes interruption evidence for the current turn

#### Scenario: Interrupt notice with concurrent activity does not mask the turn
- **WHEN** a `Conversation interrupted` notice is visible and a current status row shows the turn still running
- **THEN** the profile does not expose interruption evidence from that notice alone

### Requirement: Codex 0.162.x operator surfaces block input admission
For codex versions at or above the support floor, the workspace-trust screen, list-selection pickers, the startup warnings screen, and the send-input-to-terminal dialog SHALL be blocking overlays: while one is mounted the surface reports not accepting input, not editing, not ready, and no pending input, and SHALL NOT manufacture success, interruption, or known failure. Recognition SHALL use bounded structure plus essential semantic tokens rather than exact full-sentence literals.

#### Scenario: Trust screen blocks admission under bypass
- **WHEN** codex is launched with bypass approvals and sandbox settings in an untrusted git workdir and shows `Trust this folder?`
- **THEN** the profile reports a blocking overlay with closed input admission and not-ready posture

#### Scenario: List picker blocks admission via the 0.162 footer
- **WHEN** the current Codex surface shows a selection list with the `enter select · esc back` footer
- **THEN** the profile reports a blocking overlay rather than a prompt-editing surface

#### Scenario: Startup warnings screen blocks admission
- **WHEN** the current Codex surface shows a `Warnings · N of M · Startup` screen with an `esc dismiss` affordance
- **THEN** the profile reports a blocking overlay until the warnings screen is dismissed

### Requirement: Codex temporal hints are dock-aware
For codex versions at or above the support floor, temporal active-turn evidence SHALL persist while latest-turn content grows and no `Worked for` dock has appeared, because 0.162 hides the status row while the final answer streams. Temporal hints SHALL end once the dock appears. A status-row absence of about one second or less with no dock SHALL NOT by itself end the turn. Temporal hints SHALL require current-turn content evidence, so startup or editing redraws do not manufacture activity.

#### Scenario: Streaming growth without a status row stays active
- **WHEN** recent Codex snapshots show latest-turn content growing, the status row is hidden, and no `Worked for` dock is present
- **THEN** the profile may expose temporal active-turn evidence for the shared tracker

#### Scenario: Docked Worked-for marker ends temporal hints
- **WHEN** a `Worked for` dock has appeared in the latest-turn region
- **THEN** temporal active-turn evidence for that turn ends even if later snapshots redraw nearby content

#### Scenario: Brief status-row blink does not end the turn
- **WHEN** the status row disappears for about one second or less mid-turn with no dock and turn content continues
- **THEN** the profile carries active evidence across the blink instead of manufacturing a ready seam

#### Scenario: Startup or editing redraw does not manufacture activity
- **WHEN** snapshot changes occur without current-turn content evidence such as an assistant bullet or numbered-stream line
- **THEN** the profile does not emit temporal active-turn evidence from redraw alone

### Requirement: Codex TUI state tracking is deprecated and warns on every use

The `codex_tui` screen-scraping detector and legacy Codex `local_interactive` tracking path SHALL be marked as planned for retirement. Ordinary Codex UX SHALL NOT offer or select them. Whenever `codex_tui` tracking is invoked via `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1`, historical replay, or read-only inspection/stop of a pre-existing legacy session, Houmao SHALL emit an explicit deprecation warning directing users to the default `codex_app_server_tui` backend.

#### Scenario: Using forced legacy Codex TUI tracking emits a retirement warning

- **WHEN** an operator forces `HOUMAO_CODEX_LEGACY_TUI_TRACKING=1` to run or track a Codex `local_interactive` session
- **THEN** Houmao emits a visible warning stating that Codex TUI state tracking is deprecated and planned for retirement in favor of the default app-server-backed Codex TUI

#### Scenario: Historical Codex replay remains functional with a deprecation warning

- **WHEN** a developer replays frozen `0.162.1` Codex recordings through `shared_tui_tracking`
- **THEN** the retained `0.162.x` `codex_tui` detector reduces the recording with its existing qualification behavior while emitting a deprecation warning
