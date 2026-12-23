## REMOVED Requirements

### Requirement: `project agents launch` supports explicit preserved-home reuse
**Reason**: Overlapping `stopped -> active` launch semantics are replaced by explicit home-vs-process lifecycle verbs so `project agents launch` performs fresh birth only.
**Migration**: Use `houmao-mgr project agents rebuild --agent-id <id> --profile <name>` followed by `houmao-mgr agents single --agent-id <id> start`.

### Requirement: `project agents launch` supports launch-owned managed force takeover
**Reason**: Implicit live-predecessor replacement with dual `keep-stale|clean` modes blurred stop, rebuild, and removal into one launch flag.
**Migration**: To rebuild while preserving the home, run `stop`, `project agents rebuild`, and `start`; for a clean replacement, run `agents single --agent-id <id> remove --force --purge` followed by `project agents launch`.
