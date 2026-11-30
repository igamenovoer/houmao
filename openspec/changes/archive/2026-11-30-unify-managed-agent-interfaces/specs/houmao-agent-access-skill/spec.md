# Spec Delta

## MODIFIED Requirements

### Requirement: Peer Guidance Uses Verified Gateway Coordinates

The access routine SHALL explain public identity and verified gateway coordinates. Ordinary operations SHALL use the canonical manager command with harness signing. Explicit integrations SHALL use `houmao-mgr internals gateway call`, trusted base URL, owner, context, generation, presence and applicable TLS authority. The skill SHALL keep credential material out of prompts, diagnostics and ordinary results.

#### Scenario: Managed Peer Calls a Gateway Across Accounts

- **WHEN** a peer needs to perform an authorized routine operation on an explicit target
- **THEN** the skill resolves its canonical managed command and verifies source and target independently
- **AND** a caller explicitly requesting integration-level signed HTTP receives the scoped integration client and exact canonical route
