# Spec Delta

## MODIFIED Requirements

### Requirement: Agent entrypoint routes post-3.0.0 agent-facing surfaces accurately

The entrypoint SHALL route managed team communication to `agents self chat`, address-based mail to `agents self email`, an attributed peer task to selected-agent `work submit`, and a privileged verbatim turn to scoped `control prompt`. It SHALL distinguish offline command learning from caller-scoped live capabilities and preserve existing access, browser and usage routes.

#### Scenario: Managed agent routes request, CCCC, or usage queries accurately

- **WHEN** a managed agent is learning how to communicate, inspect usage, or find a live capability
- **THEN** the chooser gives the corresponding manager command and its target type, including CCCC Actors for self chat and Houmao agent IDs for peer work
- **AND** informational help remains local, and substantive operations verify fresh self and the selected authority

## ADDED Requirements

### Requirement: Agent Orientation Names a Discoverable Starting Point

Managed orientation SHALL give `houmao-mgr agents self --help`, distinguish it from `agents self capabilities`, and explain default gatewayed posture (`gateway_mode: managed`, fail-closed when dead) versus explicit barebone mode (`--no-gateway`, one-off outbound sender and local email only). Agents SHALL discover routine commands through the CLI without private skill paths or manual gateway URLs.

#### Scenario: A Managed Peer Has Never Used Team Chat

- **WHEN** it opens the public entrypoint or manager help with only its team objective
- **THEN** it can find `chat members`, the addressed inbox and the ordinary send example through the managed command tree
- **AND** it can discover that full text requires an explicit get-body operation and that only mark-read acknowledges the message
