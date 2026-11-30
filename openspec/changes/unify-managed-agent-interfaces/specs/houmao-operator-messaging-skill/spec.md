# Spec Delta

## MODIFIED Requirements

### Requirement: Operator messaging distinguishes attributed work requests, direct prompts, and CCCC chat

Operator messaging guidance SHALL distinguish `work submit` (gatewayed targets only), `control prompt` (gatewayed targets via gateway; barebone `--no-gateway` targets via unserialized local immediate control), email, and CCCC chat (gatewayed Actors only). It SHALL report the strongest confirmed admission outcome and treat a dead gateway as a dead agent requiring `relaunch`.

#### Scenario: Operator clarifies or dispatches packets across request, prompt, mail, or CCCC

- **WHEN** an operator chooses an attributed work request, verbatim native prompt, email, or team communication
- **THEN** the guidance gives the canonical managed operation, identifies the target, `gateway_mode` requirements, and effect, and rejects `work submit`, queues, or CCCC against barebone (`--no-gateway`) or dead-gateway targets
- **AND** an operator acting through integration-only authority uses its explicit client and cannot present public input as an authenticated peer request
