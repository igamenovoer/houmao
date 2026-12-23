# Spec Delta

## MODIFIED Requirements

### Requirement: Advanced usage pattern fixes v2 mail contract examples and covers CCCC and work requests

Advanced coordination guidance SHALL use the canonical email messages query and typed lifecycle payloads, preserve binding and archive authority, and describe CCCC push/poll timing independently of the managed chat inbox. Pairwise work requests SHALL use selected-agent `work submit`. Guidance SHALL distinguish managed commands from explicit standalone `houmao-cccc --profile NAME` use. Both SHALL require the shared CCCC gateway. Only the managed path SHALL provide automatic agent notifications.

#### Scenario: Notifier mail loop example uses valid schema v3 without include_body

- **WHEN** an agent follows an email notifier, peer work, or team-chat example
- **THEN** the examples use a verified email channel and binding, bounded `GET /v1/email/{channel}/messages`, and authorized explicit lifecycle actions
- **AND** ordinary team communication uses `agents self chat`, and an attributed task uses `agents single --agent-id ID work submit`

#### Scenario: A Peer Has No Live Gateway

- **WHEN** an independent caller has no agent gateway but has an enrolled profile
- **THEN** the guidance shows explicit `houmao-cccc --profile NAME chat send`, `chat inbox` and `mail peek` through the CCCC gateway
- **AND** it explains that a bare launch grants no managed CCCC authority and the profile grants no automatic prompts or native daemon access

#### Scenario: A Managed Gateway Fails During a Send

- **WHEN** an agent loses a managed send result
- **THEN** the guidance directs recovery of the owning agent gateway and reconciliation of the original operation ID
- **AND** it excludes retry through a profile, another Actor or email

#### Scenario: A Busy Agent Reads a Message

- **WHEN** an agent wants to open a selected chat item before the next notification
- **THEN** guidance uses `chat inbox`, `chat get-body HANDLE` and optional `chat mark-read HANDLE`
- **AND** it distinguishes those operations from `cccc-mail consume` and from evidence of task completion
