## ADDED Requirements

### Requirement: Runtime supports non-starting session preparation with persisted gateway configuration

For every stopped-revival-capable backend, the runtime SHALL support preparing a session manifest (`has_started = false`, `native_surface = null`, planned tmux socket/name, resolved mailboxes) and, in managed mode, gateway capability, desired configuration, and mail-notifier appendix without starting tmux, a provider process, or a gateway listener. Preparation failures SHALL skip registry publication and roll back fresh Hermes profiles.

#### Scenario: Managed-mode preparation persists gateway desired configuration without launching listeners

- **WHEN** an operator prepares a managed agent with `--no-start`, `--gateway-port 18080`, `--gateway-background`, and `--plugins-config plugins.yaml`
- **THEN** the session directory contains the validated session manifest, gateway capability manifest, and persisted desired gateway configuration carrying the port, background execution mode, and plugin selection
- **AND THEN** no gateway process is listening on port `18080` and no live-body gateway recovery continuity file is written

#### Scenario: Bare-mode preparation omits gateway configuration artifacts

- **WHEN** an operator prepares a managed agent with `--no-start --no-gateway`
- **THEN** the session manifest records `gateway_mode = "bare"` and `native_surface = null`
- **AND THEN** no gateway desired configuration or gateway listener is created

#### Scenario: Web-mode preparation succeeds without a live browser surface

- **WHEN** an operator prepares a `dsh` or `kimi` agent with `--mode web --no-start`
- **THEN** the session manifest persists with `mode = "web"`, `native_surface = null`, and a prepared never-started backend state
- **AND THEN** no web server process or browser endpoint is started

### Requirement: Reviving a prepared never-started session performs first launch cleanly

Starting a prepared never-started agent via selected-agent relaunch SHALL create its first live tmux session, provider process, native surface, and configured gateway from persisted artifacts without rebuilding the home. On that initial start, the runtime SHALL skip live-body gateway recovery, SHALL default chat-session selection to `new` unless explicitly overridden, and SHALL mark the session started once live.

#### Scenario: First relaunch of a prepared agent ignores stored profile relaunch chat policy

- **GIVEN** a launch profile with `relaunch.chat_session.mode = "tool_last_or_new"`
- **AND GIVEN** an agent prepared from that profile with `--no-start`
- **WHEN** the operator runs `houmao-mgr agents single --agent-id <id> relaunch` without `--chat-session-mode`
- **THEN** the agent starts its first live session as a fresh chat (`new`) and attaches its configured gateway from persisted desired configuration
- **AND WHEN** the agent is later stopped and relaunched a second time without `--chat-session-mode`
- **THEN** the second relaunch applies the profile's stored `tool_last_or_new` policy

#### Scenario: First relaunch attaches persisted gateway plugins and listener settings

- **GIVEN** an agent prepared with `--no-start`, `--gateway-background`, and `--plugins-config plugins.yaml`
- **WHEN** the operator runs `houmao-mgr agents single --agent-id <id> relaunch`
- **THEN** the agent starts in tmux, clears its never-started state, attaches the background gateway with the persisted plugin configuration, and transitions to an active registry record

#### Scenario: Failed first revival rolls back to stopped prepared state

- **GIVEN** an agent prepared with `--no-start`
- **WHEN** its first `relaunch` fails during provider or gateway startup
- **THEN** the runtime cleans up any partial live process or tmux session and leaves the agent non-active rather than publishing a false active record
