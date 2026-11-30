# Tasks

## 1. Record the Last Hermes Startup Step

- [x] 1.1 Define the private progress record and its fixed phase labels beside the existing service record helpers. Add unit coverage for atomic replacement, owner-only permissions, and rejection of missing, malformed, unknown, and mismatched generation or incarnation records.
- [x] 1.2 Publish progress before each blocking startup step in `HermesAcpServiceProvider.start()`. Extend the fake-peer tests to observe profile setup, ACP initialization, fresh session creation, exact resume, session verification, and edit-mode verification. Check that a progress write error leaves the native startup outcome authoritative.
- [x] 1.3 Mark readiness publication in the Hermes supervisor before its final process, connection, and socket checks. Exercise that boundary in a service-owner test and verify that the marker alone produces neither a ready descriptor nor successful prompt admission. [Supervisor tests](../../../tests/unit/agents/realm_controller/test_service_owner.py) · [ACP tests](../../../tests/unit/agents/realm_controller/test_hermes_acp_service.py)

## 2. Render the Timeout and Retain the Private Log

- [x] 2.1 Update the Hermes service wait to check for failure and readiness at the deadline, then format a timeout from the original wait budget and verified progress. Use a controlled clock to test a specific failure, a valid descriptor and probe, a rejected probe, a late progress update, and the fallback for unavailable progress.
- [x] 2.2 Verify the fixed `provider-stderr.log` path using file metadata and register it with the manager's active startup transaction before raising a timeout. Test valid, absent, symlinked, and non-private files. Assert that a synthetic marker in log contents never appears in the error.
- [x] 2.3 Exercise the owner-side manager launch error and explicit relaunch result. Verify that a new attempt reports its own step and log, a log can be reported when the phase is unknown, and a stall before log creation prints only the available phase or readiness wait.
- [x] 2.4 Update the Service section of the Hermes operator reference. Give a timeout example and explain how to find the retained log on the execution owner. Check the wording against the launch and relaunch tests. [Hermes service reference](../../../docs/reference/run-phase/hermes-modes.md#service)

## 3. Verify the Complete Failure Path

- [x] 3.1 Exercise a stalled service through owner-side manager launch and real fresh-launch rollback in `tests/integration/agents/realm_controller/`. Use an isolated tmux socket, clear `TMUX` and `TMUX_PANE`, and expire the test deadline after the supervisor has recorded a known step and opened its private log. Read the advertised path after the command returns, verify its permissions, and confirm that the failed launch's process and private startup configuration were cleaned up. [Isolated startup test pattern](../../../tests/integration/agents/realm_controller/test_registry_runtime_contract.py)
- [x] 3.2 Run the new integration case with `pixi run pytest` and the existing Hermes shared-host and service-owner suites. Run `pixi run test`, `pixi run lint`, and `pixi run typecheck`. Record the commands and results alongside strict OpenSpec validation for this change.

## Verification

The integration test ran the owner-side manager and packaged supervisor with a synthetic Hermes gateway and ACP peer on an isolated tmux socket. The peer stalled during session creation. After rollback, the test opened the path printed by the CLI, verified mode `0600`, and confirmed both processes had exited. Both pytest runs cleared `TMUX` and `TMUX_PANE` and used private `TMUX_TMPDIR` directories. [Integration test](../../../tests/integration/agents/realm_controller/test_hermes_service_startup_timeout.py)

| Command | Result |
| --- | --- |
| `pixi run --locked pytest -q tests/integration/agents/realm_controller/test_hermes_service_startup_timeout.py tests/unit/agents/realm_controller/{test_hermes_startup_diagnostics,test_hermes_acp_service,test_service_owner,test_hermes_shared_native}.py` | 52 passed |
| `pixi run --locked test` | 6,253 passed, 15 skipped |
| `pixi run --locked lint` | Passed |
| `pixi run --locked typecheck` | Passed across 613 source files |
| `openspec validate fix-hermes-service-startup-timeout-diagnostics --type change --strict` | Passed |
