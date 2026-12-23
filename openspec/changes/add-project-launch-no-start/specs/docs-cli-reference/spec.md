## ADDED Requirements

### Requirement: CLI reference documents `--no-start` on project agent launch and start-later workflows

`docs/reference/cli/houmao-mgr.md` and `docs/getting-started/launch-profiles.md` SHALL document `--no-start` on `houmao-mgr project agents launch` as an override-only flag that prepares a stopped relaunchable agent (`stop_reason: prepared`) without starting live processes, rejects `--force` and `--env-set`, and supports starting later via `agents single --agent-id <id> relaunch` or `project agents launch ... --reuse-home`.

#### Scenario: Reader finds `--no-start` options and start-later workflow in CLI reference

- **WHEN** a reader looks up `houmao-mgr project agents launch` in `docs/reference/cli/houmao-mgr.md`
- **THEN** the options table documents `--no-start` alongside `--reuse-home` and `--force`
- **AND THEN** the page explains the `--force` and `--env-set` exclusions and shows both `agents single --agent-id <id> relaunch` and `project agents launch ... --reuse-home` as the start-later commands

#### Scenario: Reader finds `--no-start` override-only posture in the launch-profiles guide

- **WHEN** a reader reads the launch-override rules in `docs/getting-started/launch-profiles.md`
- **THEN** the guide lists `--no-start` as a one-shot launch option that does not persist into stored launch profiles
