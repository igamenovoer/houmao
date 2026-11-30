# Spec Delta

## MODIFIED Requirements

### Requirement: Houmao provides a packaged `houmao-agent-gateway` system skill

The system SHALL package a Houmao-owned system skill named `houmao-agent-gateway` under the maintained system-skill asset root.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

That skill SHALL instruct agents and operators to handle gateway-specific work through these supported surfaces:

- `houmao-mgr agents single ... gateway status` and `agents self gateway status`
- `houmao-mgr agents single ... gateway web-entry|terminal-entry`
- `houmao-mgr agents self control prompt|interrupt` and `agents single ... control prompt|interrupt`
- `houmao-mgr agents single ... gateway send-keys`
- `houmao-mgr agents single ... gateway tui state|history|watch|note-prompt`
- `houmao-mgr agents single ... gateway reminders list|get|create|set|remove`
- `houmao-mgr agents single ... gateway mail-notifier status|enable|disable`
- managed-agent HTTP routes under `/houmao/agents/{agent_ref}/gateway...`, including gateway reminder routes when the task is operating through pair-managed authority
- direct live gateway HTTP only when the exact live `{gateway.base_url}` is already available and the task genuinely needs a gateway-only surface such as `/v1/status`, `/v1/reminders`, or `/v1/mail-notifier`

The top-level `SKILL.md` for that packaged skill SHALL serve as an index/router that selects one local action-specific document for:

- `lifecycle` (explaining permanent launch-time `gateway_mode`, foreground auxiliary-window default vs. `--gateway-background`, explicit `--no-gateway` barebone opt-in, dead gateway = dead agent recovery via `relaunch`, and retirement of live `gateway attach`/`detach`)
- `discover`
- `gateway-services`
- `reminders`
- `mail-notifier`

That packaged skill SHALL remain the canonical Houmao-owned skill for gateway-specific posture, discovery, gateway-only control, and reminder work whether the caller is another agent with an installed Houmao skill home or an external operator standing outside the managed session.

That packaged skill SHALL treat these surfaces as explicitly out of scope:

- `agents launch|stop|relaunch|cleanup` (delegated to `houmao-agent-instance`)
- retired live `gateway attach` and `gateway detach`
- `project specialist create|list|get|remove`
- ordinary prompt or mailbox work that is already satisfied by `houmao-agent-messaging` and the mailbox skills
- mailbox transport-specific filesystem or Stalwart internals
- inventing new `houmao-mgr`, managed-agent API, or direct gateway routes that the current implementation does not expose

#### Scenario: Installed skill points the caller at the supported gateway surfaces

- **WHEN** an agent or operator opens the installed `houmao-agent-gateway` skill
- **THEN** the skill directs the caller to the supported gateway lifecycle, reminder, notifier, and gateway-only control surfaces
- **AND THEN** it does not redirect the caller to unrelated live-agent lifecycle, ordinary messaging, or transport-local mailbox repair work

#### Scenario: Installed skill routes to action-specific local guidance

- **WHEN** an agent reads the installed `houmao-agent-gateway` skill
- **THEN** the top-level `SKILL.md` acts as an index/router for lifecycle, discovery, gateway-only services, reminders, and notifier guidance
- **AND THEN** the detailed workflow lives in local action-specific documents rather than in one flattened entry page

#### Scenario: Installed skill keeps non-gateway concerns out of scope

- **WHEN** an agent reads the installed `houmao-agent-gateway` skill
- **THEN** the skill marks ordinary prompt/mail flows, transport-specific mailbox internals, and unrelated live-agent lifecycle work as outside the packaged skill scope
- **AND THEN** it does not present `houmao-agent-gateway` as the generic replacement for `houmao-agent-instance`, `houmao-agent-messaging`, or the mailbox skills

### Requirement: `houmao-agent-gateway` uses the supported discovery contract for current-session, live-binding, and mailbox-gateway work

The packaged `houmao-agent-gateway` skill SHALL tell the caller to recover omitted target selectors from the current user prompt first and from recent chat context second when those values were stated explicitly.

The skill SHALL NOT guess a missing required target, live gateway base URL, or discovery lane that is not explicit in current or recent conversation context.

#### Scenario: Acceptance criteria

- **GIVEN** a case covered by this requirement
- **THEN** the applicable criteria below hold

For current-session lifecycle work inside the owning managed tmux session, the skill SHALL describe manifest-first targeting through:

- `HOUMAO_MANIFEST_PATH` when present and valid, then
- `HOUMAO_AGENT_ID` plus fresh shared-registry resolution when that manifest pointer is missing or stale.

For live gateway binding discovery, the skill SHALL describe `HOUMAO_AGENT_GATEWAY_HOST`, `HOUMAO_AGENT_GATEWAY_PORT`, `HOUMAO_GATEWAY_STATE_PATH`, and `HOUMAO_GATEWAY_PROTOCOL_VERSION` as the live-binding publication surface when a gateway is already attached.

For mailbox-related gateway work that needs the exact shared `/v1/email/*` endpoint, the skill SHALL direct the caller to `houmao-mgr agents self email resolve-live` or `GET /houmao/agents/{agent_ref}/mail/resolve-live` and SHALL use the returned `gateway.base_url` when it exists.

The skill SHALL NOT describe retired `HOUMAO_GATEWAY_ATTACH_PATH` or `HOUMAO_GATEWAY_ROOT` as the supported current-session attach contract.

The skill SHALL NOT guess a direct gateway host or port when the exact live `gateway.base_url` is unavailable.

#### Scenario: Current-session lifecycle discovery stays manifest-first

- **WHEN** an attached agent needs to resolve its own managed-agent gateway context from inside the owning tmux session
- **THEN** the skill directs that agent to the manifest-first `HOUMAO_MANIFEST_PATH` then `HOUMAO_AGENT_ID` discovery contract
- **AND THEN** it does not present retired attach-path env vars as the authoritative current-session attach workflow

#### Scenario: Mailbox-related gateway work uses the mailbox live resolver

- **WHEN** the gateway task needs the exact current shared mailbox gateway endpoint
- **THEN** the skill directs the caller to `houmao-mgr agents self email resolve-live` or the managed-agent `mail/resolve-live` route
- **AND THEN** it does not teach the caller to derive that endpoint by scraping live gateway env vars or guessing a loopback port

#### Scenario: Missing live gateway URL requires supported discovery or a higher-level path

- **WHEN** the requested gateway task would require direct live gateway HTTP
- **AND WHEN** the current context does not provide an exact live `gateway.base_url`
- **THEN** the skill does not guess a gateway host or port
- **AND THEN** it instead directs the caller to a supported higher-level `houmao-mgr agents gateway ...` or `/houmao/agents/{agent_ref}/gateway...` surface when one exists

#### Scenario: A Managed Peer Chooses a Qualified Service

- **WHEN** the caller needs the operations currently usable by the verified self runtime
- **THEN** the skill gives `houmao-mgr agents self capabilities` and distinguishes it from installed syntax, process health and a minimal public endpoint descriptor
- **AND** a down or ambiguous service gives an actionable selection or availability result without trying a direct Actor profile

### Requirement: Agent gateway covers plugin overrides, public dashboard, service/web routes, open-browser, and CCCC

The gateway skill SHALL cover permanent launch-time gateway posture, browser and service inspection, launch-time plugin configuration, and the public descriptor. For routine managed CCCC use it SHALL direct gatewayed agents to the manager-contributed `chat` and `cccc-mail` commands and the corresponding instance-prefixed HTTP resources, and note that barebone (`--no-gateway`) agents cannot use managed CCCC.

#### Scenario: Gateway surfaces cover CCCC plugin routes, open-browser, and dashboard states

- **WHEN** a caller configures plugins at launch, inspects a gateway, or uses CCCC chat
- **THEN** the respective guidance explains launch-time plugin selection, local browser entry, public versus authorized discovery, and typed chat operations
- **AND** copyable examples distinguish `--gateway-base-url` from resource URLs and keep native provider access in integration guidance

### Requirement: Agent gateway preserves attach/launch separation, foreground default, 60s web-entry, and env bans

`houmao-agent-gateway` SHALL preserve `## Actor Frame Gate`, permanent launch-time `gateway_mode` (gatewayed default, `--no-gateway` barebone, dead gateway recovery via `relaunch`, retired `attach`/`detach`), foreground tmux default (`--gateway-background` opt-in), 60-second single-use `web-entry` URLs, live ranked reminders, `mail-notifier` `appendix_text`, and banned legacy env vars (`HOUMAO_GATEWAY_ATTACH_PATH`, `HOUMAO_GATEWAY_ROOT`).

#### Scenario: Retired gateway environment variables remain prohibited

- **WHEN** an agent needs the current gateway or mailbox endpoint or wants to recover a dead gateway
- **THEN** `houmao-agent-gateway` uses `gateway status`, `agents self email resolve-live`, or `relaunch` and never uses retired `HOUMAO_GATEWAY_ATTACH_PATH`, `HOUMAO_GATEWAY_ROOT`, `gateway attach`, or `gateway detach`

## REMOVED Requirements

### Requirement: `houmao-agent-gateway` teaches foreground-first gateway attach posture

**Reason**: Live post-launch `gateway attach` is retired; managed launches now start gateways by default in foreground auxiliary-window mode unless `--gateway-background` or `--no-gateway` is supplied at launch.

**Migration**: Teach foreground-first gateway launch posture under `houmao-agent-instance` and `houmao-agent-gateway` lifecycle guidance.
