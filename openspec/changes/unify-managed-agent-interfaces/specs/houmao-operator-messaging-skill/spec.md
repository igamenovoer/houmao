# Spec Delta

## MODIFIED Requirements

### Requirement: Operator messaging distinguishes attributed work requests, direct prompts, and CCCC chat

Operator messaging guidance SHALL distinguish selected-agent `work submit` under requester authority, `control prompt` under the applicable control permission, address-based email, and CCCC chat through the selected managed Actor. It SHALL report the strongest confirmed admission result for the target runtime.

#### Scenario: Operator clarifies or dispatches packets across request, prompt, mail, or CCCC

- **WHEN** an operator chooses an attributed work request, verbatim native prompt, email, or team communication
- **THEN** the guidance gives the canonical managed operation and identifies the target and effect
- **AND** an operator acting through integration-only authority uses its explicit client and cannot present public input as an authenticated peer request
