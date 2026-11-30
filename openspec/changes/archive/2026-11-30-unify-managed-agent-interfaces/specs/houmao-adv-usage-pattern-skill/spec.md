# Spec Delta

## MODIFIED Requirements

### Requirement: Advanced usage pattern fixes v2 mail contract examples and covers CCCC and work requests

Advanced coordination guidance SHALL use the canonical email messages query and typed lifecycle payloads, preserve binding and archive authority, and describe CCCC push/poll timing independently of the managed chat inbox. Pairwise work requests SHALL use selected-agent `work submit`. Direct Actor operations SHALL be separately identified.

#### Scenario: Notifier mail loop example uses valid schema v3 without include_body

- **WHEN** an agent follows an email notifier, peer work, or team-chat example
- **THEN** the examples use a verified email channel and binding, bounded `GET /v1/email/{channel}/messages`, and authorized explicit lifecycle actions
- **AND** ordinary team communication uses `agents self chat`, and an attributed task uses `agents single --agent-id ID work submit`
