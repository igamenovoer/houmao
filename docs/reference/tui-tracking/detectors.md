# TUI Tracking Detectors

Module: `src/houmao/shared_tui_tracking/detectors.py` — Shared detector/profile contracts plus compatibility exports.

## Detector Selection

```mermaid
flowchart TD
    TOOL["tool name"]
    AID["app_id_from_tool(tool)"]
    CC["claude_code"]
    CX["codex_tui"]
    OT["other app_id"]
    DPR["DetectorProfileRegistry"]
    VM["Version matching"]
    CCD["Claude >=2.1.296 profile<br/>no upper bound, no fallback"]
    CXD["Codex >=0.162.1 profile (deprecated, replay and legacy fallback only)"]
    KMD["Kimi >=2.1.1 profile<br/>no upper bound, no fallback"]
    BEST["Best detector for<br/>observed CLI version"]

    TOOL --> AID
    AID -->|"claude → claude_code"| CC --> CCD
    AID -->|"codex → codex_tui"| CX --> CXD
    AID -->|"kimi → kimi_code"| KMD
    AID -->|"unrecognized"| OT --> DPR --> VM --> BEST
```

Structured native TUI backends (`codex_app_server_tui` and `hermes_tui`) and structured service, headless, or web backends (including `codex_app_server` and `codex_headless`) do not use `DetectorProfileRegistry`. Those backends derive state from native control contracts and bypass screen-scraped TUI detector qualification.

## BaseTrackedTurnSignalDetector

Abstract base class defining the contract for all TUI signal detectors. Each detector is responsible for analyzing a single observation frame (a raw pane snapshot and parsed surface context) and producing structured turn signals.

### Properties

| Property | Type | Description |
|---|---|---|
| `temporal_window_seconds` | `float` | The time window (in seconds) over which this detector considers recent frames for temporal analysis |

### Methods

#### `detect(output_text, parsed_surface) → DetectedTurnSignals`

**Abstract.** Performs one-frame signal detection on the given pane output text and parsed surface context. Returns a `DetectedTurnSignals` instance capturing all observable signals from this single frame — prompt visibility, active evidence, error patterns, completion candidates, and surface signature.

This method must be stateless with respect to the detector instance; all temporal reasoning is handled separately via `build_temporal_frame` and `derive_temporal_hints`.

#### `build_temporal_frame(output_text, signals, observed_at_seconds) → object | None`

Builds a temporal profile frame from the current observation. The returned frame object is detector-specific and is accumulated into a sliding window for `derive_temporal_hints`. Returns `None` if the detector does not support temporal profiling.

#### `derive_temporal_hints(recent_frames) → TemporalHintSignals`

Derives lifecycle hints from a window of recent temporal frames. These hints inform the state machine about patterns that are only visible across multiple observations — such as sustained activity, stalled output, or gradual convergence toward a ready state.

## Concrete Detectors

### Claude Code Detectors

- **`ClaudeCodeSignalDetectorV2_1_X`** — The single maintained Claude Code profile, selected for every observed version at or above the 2.1.296 support floor, with no upper bound. Qualified against the frozen 2026-10-12 campaign recordings of Claude Code 2.1.296 (`context/campaigns/debug/2026-10-12-claude-code-tui-parsing/`; session-1 1.0000/1.0000, session-2-002 1.0000/1.0000, session-2-001 1.0000/0.9995 on the admission booleans, zero false-ready). Modal surfaces (workspace trust, `Do you want to …` approval panels with their cancel footer, the `Select model` picker) force all four surface booleans to `no` with activity suppressed while mounted. Completion reads from the `✻ <Verb> for <Nm Ns>` dock scoped to the latest-turn region; busy evidence uses the `esc to interrupt` footer as primary with a suffix-tolerant spinner as secondary, and readiness asserts `no` while busy. Interruption matches `⎿ Interrupted` and `⎿ User rejected` status lines; queued input reads from the composer placeholder (`Press up to edit queued messages`); success candidacy is refused while the composer carries a draft; the settle-identity signature hashes state-bearing lines only. The temporal channel (600 s window) infers silent Esc aborts (active → idle with no modal, no interrupt line, no fresh region dock), carries busy evidence across the slash-autocomplete blink, and restores a pre-modal interrupted outcome on modal dismissal. The class carries `qualified_through_version = "2.1.296"` metadata.

Claude has no fallback detector: an observed version below 2.1.296, or unparseable version metadata, raises `UnsupportedToolVersionError` at tracker resolution. Pre-2.1.296 Claude profiles (`FallbackClaudeDetector`, the 2.1.81-era registration) were removed; older recordings are historical evidence only.

### Codex TUI Detectors (Deprecated)

Codex TUI state tracking through `codex_tui` is deprecated and planned for retirement. Ordinary Codex `tui` launches use the structured `codex_app_server_tui` backend instead of screen scraping. Houmao retains `CodexTuiSignalDetectorV0_162_X` (also aliased as `CodexTuiSignalDetector` and `CodexTrackedTurnSignalDetector`) strictly for historical `0.162.1` recording replay and `HOUMAO_CODEX_LEGACY_TUI_TRACKING`-forced legacy fallback. Pre-existing legacy Codex `local_interactive` sessions can also invoke it during read-only inspection and stop.

The retained `0.162.x` profile matches observed Codex versions at or above `0.162.1` with no upper bound. Its registration carries `qualified_through_version = "0.162.1"`, `deprecated = True`, and an explicit `deprecation_warning` naming `codex_app_server_tui`. Resolving `codex_tui` emits both a Python `DeprecationWarning` and a structured `shared_tui_tracking.registry` warning log (`event = "deprecated_profile_resolved"`) across `0.162.1` and newer builds such as `0.173.0`. Below `0.162.1`, or when version metadata cannot be parsed, resolution raises `UnsupportedToolVersionError` because Codex registers no fallback detector.

This profile was qualified against the frozen 2026-10-12 campaign recordings of codex-cli `0.162.1` (`context/campaigns/debug/2026-10-12-codex-tui-parsing/`; session-1 0.9995/0.9984 and session-2 1.0000/1.0000 on admission booleans). Busy evidence checks the bounded status-row label family (`Working`, `Compacting context`, and related labels) before transcript prose, tagging compaction rows with `compaction_status` so maintenance turns stay non-authoritative. Operator overlays (workspace trust, list-selection pickers, warnings screen, and approval or send-input dialogs) close input admission while mounted. Pending input comes from the queued-echo surface (`› <text>` above the status row), the completion dock is `Worked for Ns • HH:MM`, and temporal hints stay dock-aware across undocked streaming growth and brief status-row blinks. Pre-0.162 Codex profiles (`0.116.x`, `0.144.x`) were removed, and older recordings serve as historical evidence only.

### Kimi Code Detectors

- **`KimiCodeSignalDetectorV2_1_X`** — The single maintained Kimi Code profile, selected for every observed version at or above the 2.1.1 support floor, with no upper bound. Qualified against the frozen 2026-10-10 campaign recordings of kimi-code 2.1.1 (zero false-ready / zero false-busy; `context/campaigns/debug/2026-10-10-kimi-code-tui-parsing/`). Busy evidence is the live-edge spinner union (moon frames directly; braille frames qualified by the 2.1.x labels `Thinking…`/`Working…`, `Retrying (N/M)`, `Compacting context…`, `Orchestrating…`, `… Agent Running (…)`); modal surfaces (approvals, question dialog, goal-start prompt, workspace trust) report active-with-`modal_blocked` and close input acceptance; a visible composer accepts input while a turn is active; scrollback interrupt notices are suppressed while concurrent activity is visible. The class carries `qualified_through_version = "2.1.1"` metadata.

Kimi has no fallback detector: an observed version below 2.1.1, or unparseable version metadata, raises `UnsupportedToolVersionError` at tracker resolution. Pre-2.1.1 Kimi recordings are historical evidence only.

### Fallback Detectors

- **`FallbackTrackedTurnSignalDetector`** — Fallback tracked turn detector for unsupported or unrecognized tools. (Claude, Codex, and Kimi have no fallback; see above.)

## DetectorProfileRegistry

Defined in `src/houmao/shared_tui_tracking/registry.py`.

The registry resolves a supported TUI application identifier to its closest-compatible detector profile. This allows the tracking subsystem to select the correct detector implementation based on the tool and version being tracked.

### DetectorProfileRegistration

A registration entry in the registry.

| Field | Type | Description |
|---|---|---|
| `app_id` | `str` | Application identifier (e.g., `"claude_code"`, `"codex_tui"`) |
| `detector_name` | `str` | Human-readable detector name |
| `detector_version` | `str` | Detector version string |
| `minimum_supported_version` | `tuple[int, ...] \| None` | Minimum CLI version this detector supports, or `None` for fallback registrations |
| `maximum_supported_version` | `tuple[int, ...] \| None` | Exclusive upper bound for bounded evidence intervals, or `None` for an open-ended floor registration |
| `profile_factory` | callable | Factory that produces a configured detector profile |
| `qualified_through_version` | `str \| None` | Code-side metadata recording the newest CLI version the profile was qualified against, when known |
| `deprecated` | `bool` | Whether this profile is deprecated and planned for retirement (`False` by default; `True` for `codex_tui`) |
| `deprecation_warning` | `str \| None` | Operator-facing retirement warning emitted when a deprecated profile resolves, or `None` |

### ResolvedDetectorProfile

The resolved profile for one tracker session is selected when the observed version lies inside a bounded interval or at or above an open-ended floor registration. It copies `qualified_through_version`, `deprecated`, and `deprecation_warning` from the selected registration. Maintained profiles (`claude_code`, floor `2.1.296`; `kimi_code`, floor `2.1.1`) resolve silently. By contrast, resolving the retained deprecated `codex_tui` profile (floor `0.162.1`) emits a Python `DeprecationWarning` and a structured `shared_tui_tracking.registry` warning log on every qualifying version. Version gaps and missing versions use the app-specific fallback when one exists; floor-gated apps with no fallback (`claude_code`, `codex_tui`, and `kimi_code`) raise `UnsupportedToolVersionError` instead. Tests may request an exact registered detector-version override for recorded experiments.

### Structured Native Backend Bypass

Defined in `src/houmao/shared_tui_tracking/ownership.py`.

`SingleSessionTrackingRuntime`, `STRUCTURED_NATIVE_TUI_BACKENDS`, `is_structured_native_tui_backend()`, and `bypasses_tui_detector_qualification()` keep structured native backends outside screen-scraped TUI qualification. Structured native TUI backends (`codex_app_server_tui` and `hermes_tui`) and structured service, headless, and web backends (`codex_app_server`, `codex_headless`, and peers) bypass `codex_tui` detector qualification. Constructing `SingleSessionTrackingRuntime` with a bypassing backend name or a manifest recording one raises `ValueError` before `LiveSessionTracker` or `DetectorProfileRegistry.resolve()` runs.

### `app_id_from_tool(tool: str) -> str`

Maps a tool name (as used in brain recipes and backend kinds) to the canonical app ID used by the detector registry. For example, `"claude"` maps to `"claude_code"` and `"codex"` maps to `"codex_tui"`.

## App-Specific Detector Implementations

Detector implementations are organized by application under `src/houmao/shared_tui_tracking/apps/`:

### `claude_code/`

Claude Code signal detection. Contains the versioned detector implementations, surface parsing logic for Claude Code's TUI layout (prompt region, output region, status/footer bar), and pattern matchers for Claude Code-specific indicators (tool-use confirmations, permission dialogs, error banners).

### `codex_tui/` (Deprecated)

Deprecated Codex TUI signal detection with temporal hint logic, retained for historical `0.162.1` replay and `HOUMAO_CODEX_LEGACY_TUI_TRACKING`-forced fallback. Ordinary Codex `tui` sessions use `codex_app_server_tui` instead of these screen-scraping detectors. The package still holds the frozen `0.162.x` detector, surface parsers for the Codex TUI layout, and temporal profiling that tracks output growth and idle seams.

### `kimi_code/`

Kimi Code signal detection for the pi-tui surface, qualified on kimi-code 2.1.1 recordings from the 2026-10-10 debug campaign with source inspection under `extern/orphan/kimi-code`. It scopes activity to the current turn/live edge (spinner union with 2.1.x labels), treats approval detection as bounded panel structure, detects the 2.1.x modal surfaces (question dialog, goal-start prompt, workspace trust), and suppresses stale scrollback interrupt notices while concurrent activity is visible.

### `unsupported_tool/`

Fallback handler for tools that do not have a dedicated detector. Produces conservative signals that avoid false readiness or completion claims, ensuring the tracking subsystem degrades gracefully when encountering an unknown TUI application.
