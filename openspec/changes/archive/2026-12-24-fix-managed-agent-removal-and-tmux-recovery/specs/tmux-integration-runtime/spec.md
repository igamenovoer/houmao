# Spec Delta

## ADDED Requirements

### Requirement: The Owner Can Confirm Loss of a Houmao-Managed Tmux Server

For explicit lifecycle recovery, the execution owner SHALL recognize a missing session when it verifies that the recorded Houmao-managed server exited and the recorded address has no listening server. The owner SHALL require a matching generation, a safe owner-managed address, saved startup permission, and independent evidence of the original server’s exit. This check SHALL NOT start a server.

#### Scenario: The Last Session on a Private Server Disappears

- **GIVEN** an active agent launched with `--tmux-server new` and a verified server process identity
- **WHEN** the only session disappears, the server exits, and the owner confirms no server at the saved socket
- **THEN** both a missing socket file and a leftover socket with no listening server permit confirmed missing-session recovery
- **AND** `stop` can finish without a temporary control session
- **AND** `restart` can start a replacement at the saved address after settling the previous execution

#### Scenario: A Managed Default Server Exits

- **GIVEN** the owner independently verifies exit and absence of the recorded `houmao-default` server
- **WHEN** the operator restarts the agent after changing the project profile
- **THEN** the restored agent uses the original recorded address and startup permission
- **AND** recovery leaves other sessions and default address records unchanged

#### Scenario: A Missing Socket Belongs to a Running Server

- **WHEN** the socket file disappears while the original server is still alive or its identity cannot be verified
- **THEN** the owner reports inspection unavailable and preserves the active agent and its artifacts
- **AND** no process is signalled and no server is created

#### Scenario: A Probe Fails Without Proof of Exit

- **WHEN** the owner encounters a permission error, rejected query, timeout, malformed output, unsafe path, or missing ownership evidence
- **THEN** recovery reports inspection unavailable and preserves the record, session, and gateway
- **AND** neither a nonzero command status alone nor an empty result permits recovery on another socket

#### Scenario: Existing-Only and User Servers Keep Their Startup Policies

- **WHEN** the owner cannot reach an explicitly supplied existing-only socket or the user’s native default server
- **THEN** the managed-server exit rule grants no authority to assume session loss, start a server, or switch addresses

#### Scenario: The Socket Becomes Live During Recovery

- **WHEN** a server appears on the recorded socket between observation and mutation
- **THEN** the original absence finding cannot authorize teardown or replacement on that server
- **AND** a new checked observation is required before the operation can proceed
