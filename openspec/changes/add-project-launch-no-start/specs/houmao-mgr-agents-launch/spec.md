## ADDED Requirements

### Requirement: Project agent launch supports `--no-start` home preparation without starting a live instance

`houmao-mgr project agents launch` SHALL accept one-shot `--no-start` for `--profile` and `--specialist` launches. It SHALL materialize the managed home, memory seed, optional Agent Definition workspace, session manifest, non-live gateway configuration, and a stopped relaunchable registry record without starting tmux, a provider process, or a gateway listener, and SHALL never mutate stored profiles.

#### Scenario: Profile launch with `--no-start` materializes the home without starting live processes

- **WHEN** an operator runs `houmao-mgr project agents launch --profile reviewer --no-start`
- **THEN** Houmao resolves all launch-profile layers and builds the managed brain home, effective prompt, memory root, session manifest, and gateway desired configuration on disk
- **AND THEN** no tmux session, provider process, or gateway listener is started
- **AND THEN** the stored `reviewer` profile remains unchanged

#### Scenario: Completion output reports prepared state without interactive terminal handoff

- **WHEN** an operator runs `houmao-mgr project agents launch --profile reviewer --mode tui --no-start` from an interactive terminal
- **THEN** the command reports the prepared status, `agent_id`, `agent_name`, home and manifest paths, `lifecycle_state` of `stopped`, `stop_reason` of `prepared`, and `native_surface` of `null`
- **AND THEN** the command does not attach to tmux or emit an active `attach_command` or `terminal_handoff: attach`

#### Scenario: Prepared home can be started later or refreshed with `--reuse-home`

- **GIVEN** an agent prepared with `houmao-mgr project agents launch --profile reviewer --agent-id <id> --no-start`
- **WHEN** the operator later runs `houmao-mgr agents single --agent-id <id> relaunch`
- **THEN** Houmao starts the already-materialized home and its persisted gateway configuration as a live active managed agent
- **AND WHEN** the operator instead runs `houmao-mgr project agents launch --profile reviewer --agent-id <id> --reuse-home` (with or without `--no-start`)
- **THEN** Houmao reuses the preserved home directory, rebuilds Houmao-managed launch inputs on that home, and either starts the instance or leaves it prepared according to `--no-start`

### Requirement: `--no-start` rejects incompatible live-generation and takeover options before mutation

`houmao-mgr project agents launch --no-start` SHALL fail validation before mutating homes, workspaces, manifests, or registry records when combined with `--force` (either mode) or one-off `--env-set` overrides. When an active live managed agent already owns the resolved `agent_id`, `--no-start` SHALL fail without stopping or mutating that live owner.

#### Scenario: `--no-start` rejects `--force` before touching a live agent

- **WHEN** an operator runs `houmao-mgr project agents launch --profile reviewer --agent-id <id> --no-start --force`
- **THEN** the command fails validation before stopping any existing agent or modifying any runtime state
- **AND THEN** the error states that `--no-start` cannot be combined with `--force`

#### Scenario: `--no-start` rejects one-off `--env-set` overrides

- **WHEN** an operator runs `houmao-mgr project agents launch --profile reviewer --no-start --env-set FOO=bar`
- **THEN** the command fails validation before building a home or publishing registry state
- **AND THEN** the error explains that one-off `--env-set` values apply only to a live launch generation

#### Scenario: `--no-start` refuses to overwrite a live owner

- **GIVEN** a live managed agent already owns `agent_id` `<id>`
- **WHEN** an operator runs `houmao-mgr project agents launch --profile reviewer --agent-id <id> --no-start` (with or without `--reuse-home`)
- **THEN** the command fails before modifying the live agent's home, manifest, or registry record
