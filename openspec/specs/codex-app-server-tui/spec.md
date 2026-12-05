# codex-app-server-tui Specification

## Purpose

Define Houmao's app-server-backed structured Codex TUI mode (`codex_app_server_tui`), combining persistent owner-private Codex app-server RPC control with a live stock Codex TUI in tmux.

## Requirements

### Requirement: Codex structured TUI owns a private app-server and launches the live tmux TUI

A managed Codex `tui` launch using `codex_app_server_tui` SHALL admit Codex builds at or above `0.170.0`, start an owner-private `codex app-server --listen unix://` bound to the agent's private `CODEX_HOME`, verify its handshake, home, and bound thread, and then launch the stock Codex TUI in the primary tmux pane attached to that same thread via `--remote unix://`.

#### Scenario: Fresh Codex TUI binds server and tmux viewport to the same thread

- **WHEN** an operator launches a fresh managed Codex agent in `tui` mode on Codex `0.170.0` or later
- **THEN** Houmao starts an owner-private `codex app-server` on the private `CODEX_HOME` Unix socket, creates one durable thread with the resolved workspace, role instructions, and permission policy, and starts `codex resume <thread_id> --remote unix://` in the primary tmux pane
- **AND THEN** Houmao publishes `mode="tui"`, `backend="codex_app_server_tui"`, `evidence_source="tui_native"`, and a terminal human handoff without installing a terminal screen-scraping parser

#### Scenario: Existing Codex app-server listener or foreign home is rejected

- **WHEN** an unrelated Codex app-server listener occupies the target environment or the handshake reports a different `codexHome` or below-floor version
- **THEN** startup fails explicitly before marking the agent ready and cleans up any partially created owner resources

#### Scenario: TUI attachment fails during startup

- **WHEN** the primary tmux pane cannot launch or retain the stock Codex TUI process during initial startup
- **THEN** startup fails cleanly and tears down the newly started app-server owner and tmux session

### Requirement: Codex structured TUI uses native RPC control and separates terminal attachment

Houmao SHALL perform prompt submission, interruption, live turn observation, event projection, and usage attribution for `codex_app_server_tui` exclusively through the owned app-server JSON-RPC connection. Terminal attachment (`attached`, `detached`, or `unverified`) SHALL be observed from the tmux pane identity independently of native server readiness, and parser-specific operations SHALL report unsupported.

#### Scenario: Operator sends a prompt and watches it run live in tmux

- **WHEN** a manager, gateway, mailbox, plugin, or AG-UI caller submits a prompt to an idle `codex_app_server_tui` agent while the tmux TUI is attached
- **THEN** Houmao dispatches `turn/start` with `clientUserMessageId` over the app-server connection and streams live turn activity and completion from native notifications
- **AND THEN** the attached Codex TUI in tmux displays the prompt and streams the turn live without Houmao injecting terminal keystrokes

#### Scenario: Operator exits or switches the TUI without disrupting native ownership

- **WHEN** a human closes the Codex TUI pane or navigates to another thread inside tmux
- **THEN** the owned `codex app-server` process and pinned managed thread remain alive
- **AND THEN** observation reports the updated `terminal_attachment` separately from `connection_ready`
- **AND THEN** managed prompts and interrupts continue addressing only the pinned managed thread

#### Scenario: Parser-specific operations target Codex structured TUI

- **WHEN** a caller requests raw key dispatch (`send_keys`), gateway terminal-parser state or history routes, or TUI parser timing overrides on a `codex_app_server_tui` agent
- **THEN** Houmao rejects the operation as unsupported while keeping structured control and terminal handoff available

### Requirement: Codex structured TUI coexists safely with human TUI turns and approvals

The persistent owner subscriber SHALL track native thread status and external turns started from the tmux TUI. Ordinary Houmao prompts SHALL check native idle readiness before sending `turn/start`, SHALL NOT settle managed requests from foreign turns, and SHALL preserve human-resolvable approvals when running in `as_is` mode.

#### Scenario: Human is running a turn in the tmux TUI

- **WHEN** a human submits a prompt directly in the attached Codex TUI so the bound thread enters an active external turn
- **THEN** Houmao observes `can_accept_prompt_now=false` from native thread and turn notifications without screen scraping
- **AND THEN** ordinary managed prompt submissions refuse as busy before sending `turn/start`
- **AND THEN** notifications and completion from the human turn cannot settle or corrupt any managed request

#### Scenario: Human input wins after the final idle check

- **WHEN** a human turn begins on the bound thread after Houmao's idle check and before `turn/start` completes on the server
- **THEN** Houmao detects that the returned turn belongs to a foreign active turn rather than a fresh managed start and preserves accurate attribution without replaying the prompt

#### Scenario: Interactive approval arrives under as-is policy

- **WHEN** a `codex_app_server_tui` agent launched with `as_is` emits a supported approval or user-input server request during a turn
- **THEN** Houmao leaves the server request pending for the human in tmux, publishes `approval_pending=true` and `activity_phase="awaiting_permission"`, and clears the pending approval state upon `serverRequest/resolved`

#### Scenario: Unattended launch enforces no-prompt native permissions

- **WHEN** a `codex_app_server_tui` agent launches in `unattended` mode
- **THEN** Houmao binds the thread with `approvalPolicy="never"` and `sandbox="danger-full-access"` and bounds any residual unexpected server-initiated request without blocking unattended progress

### Requirement: Codex structured TUI lifecycle preserves exact thread continuity and clean stop

Explicit `stop` SHALL terminate both the managed tmux TUI session and the owned `codex app-server` owner and descendants. Explicit `relaunch` SHALL establish a fresh owner incarnation and tmux TUI pane, verifying and resuming the exact saved thread on continuation or creating a new thread on fresh relaunch.

#### Scenario: Exact continuation resumes the saved thread in a new server and TUI pane

- **WHEN** an operator explicitly relaunches a stopped `codex_app_server_tui` agent with `continue`
- **THEN** Houmao verifies the saved thread ID, private home, rollout, and workspace, resumes that exact thread on a fresh app-server owner, and attaches a new tmux Codex TUI pane to that thread
- **AND THEN** if the saved thread cannot be verified, relaunch fails without creating a replacement thread

#### Scenario: Explicit stop cleans up both TUI and app-server owner

- **WHEN** an operator stops a running `codex_app_server_tui` agent
- **THEN** Houmao stops the owned app-server process and descendants and removes the managed tmux session while keeping the saved thread metadata available for explicit continuation
