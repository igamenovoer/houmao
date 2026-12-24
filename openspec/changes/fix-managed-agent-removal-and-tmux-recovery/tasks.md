# Tasks

## 1. Web Supervisor Startup

- [x] 1.1 Pass an explicit provider from `kimi_web.py` and `dsh_web.py` into the shared Web supervisor. Extend `test_kimi_web_backend.py` and `test_dsh_web_backend.py` to verify that each producer selects only its own home and preserves private launch inputs.
- [x] 1.2 Validate the selected home and surface a prompt, redacted startup error when preparation fails. Extend `tests/integration/agents/dsh/web/test_supervisor_process.py` to exercise both providers in real supervisor subprocesses, including Kimi with no `DSH_HOME`, unrelated home permissions, and child cleanup.
- [x] 1.3 Update `docs/reference/run-phase/kimi-web.md` with the home requirement and startup diagnostic. Verify its launch instructions require no DSH setup and run `pixi run docs-build`.

## 2. Lifecycle Ownership and Removal

- [x] 2.1 Serialize competing owner-side lifecycle mutations outside the removable session directory. Add contention and nested-operation tests for start versus removal, rebuild versus removal, and forced stop. Verify a stale selector cannot change a replacement and no lock waits indefinitely.
- [x] 2.2 Add an owner-private, generation-bound removal receipt and conditional registry finalization in `registry_storage.py`. Use real record files in `test_registry_storage.py` to test retirement, purge, concurrent publication, untrusted receipts, changed owners, and ordinary manifest validation.
- [x] 2.3 Integrate pre-deletion validation, removal, and finalization in `runtime_cleanup.py`. Exercise both Web providers and a service control in `test_cleanup_commands.py` without mocking registry writes. Verify dry-run, memory retention, unrelated records, symlink containment, and refusal to start a retired agent.
- [x] 2.4 Handle partial failures and retry in the removal command. Inject failures before deletion, during deletion, during registry commit, and after commit. Verify diagnostics report completed effects and that retries cannot alter a reappeared directory, change action, or touch a successor.
- [x] 2.5 Update `docs/reference/registry/internals/runtime-integration.md` and the removal section of `docs/reference/run-phase/degraded-stale-recovery.md`. Check the documented retirement, purge, and retry outcomes against the command tests.

## 3. Verified Tmux Server Exit

- [x] 3.1 Capture and persist the original tmux server PID and birth token for initial launch, stopped start, and replacement. Update the terminal binding, manifest serialization, and `session_manifest.v6.schema.json`. Run the schema consistency and manifest round-trip tests, including prepared sessions without live handles.
- [x] 3.2 Distinguish exact server absence diagnostics from other failures in the shared tmux adapter. Verify `tests/unit/execution/test_tmux.py` and `test_tmux_selection.py` cover absent paths, leftover sockets, unsafe objects, wrong addresses, refused probes, and malformed or empty replies.
- [x] 3.3 Add owner-side verification in `terminal_recovery.py` for eligible managed addresses and recorded server death. Test both private and managed default paths, a still-live server with an unlinked socket, missing proof, changed owners, and existing-only and native-default policies. Verify inspection never starts a server.
- [x] 3.4 Connect the shared observation to lifecycle selection and rechecks in `managed_agents.py` and forced cleanup. Verify observation changes between selection and mutation cancel stale actions, including server replacement and generation races. Keep the existing rejected-peer tests passing.
- [x] 3.5 Update `docs/reference/run-phase/execution-contexts.md` and the probe classification table in `degraded-stale-recovery.md`. Check that the documentation distinguishes confirmed managed-server exit from unavailable inspection and preserves existing-only behavior.

## 4. Gateway Shutdown and Revival

- [x] 4.1 Record private gateway process birth evidence through startup and refresh. Test the gateway models and storage with PID reuse, changed generation, conflicting metadata, and an already exited process. Verify public discovery stays secret-free.
- [x] 4.2 Separate teardown path resolution from live capability publication in `runtime.py`. Add tests proving a missing session causes no tmux writes during detach, that only a verified predecessor is signalled, and that an owned auxiliary window can still be stopped safely.
- [x] 4.3 Reconcile gateway, supervisor, and provider ownership before broken-session stop, restart, forced removal, and retry from a stopped record. Cover Kimi and DSH Web and service paths with deterministic fixtures. Verify uncertain ownership, outstanding maintenance, or incomplete shutdown blocks replacement and deletion.
- [x] 4.4 Preserve the old service identity through teardown and roll back only acquired successor resources. Inject failures before service creation and during gateway readiness. Verify the primary error survives, a clean rollback permits retry, and incomplete rollback retains diagnostics without overwriting another generation.
- [x] 4.5 Add isolated tmux integration coverage in `tests/integration/srv_ctrl/` with real manager dispatch, registry storage, and detached gateways. Exercise session loss with a sibling, last-session loss, and a gateway that already exited. Check original ID, home, socket, chat policy, fresh generation, one healthy listener, and sibling survival. Include bare and live-body gateway-only regression checks.
- [x] 4.6 Update `docs/reference/run-phase/degraded-stale-recovery.md` and `session-lifecycle.md`. Verify the recovery diagram and commands distinguish active restart, stopped retry, irrecoverable authority loss, and safe forced removal.

## 5. CLI Exit Status

- [x] 5.1 Emit each selected-agent lifecycle result once and map unsuccessful `start`, `stop`, and `restart` results to exit 1 in `agents/core.py`. Extend `tests/unit/srv_ctrl/test_commands.py` for all print styles, success with warnings, local and delegated failures, and pre-dispatch errors.
- [x] 5.2 Exercise the installed `houmao-mgr` entry point and the fixture manager wrapper on a deliberate action failure. Assert a single parseable JSON result on stdout, warnings on stderr, a nonzero shell status, and retained failure detail without retries. Document the exit-status change in `session-lifecycle.md` and check the example against this test.

## 6. Cross-Component Verification

- [x] 6.1 Run the focused integration suites, `pixi run test`, `pixi run lint`, `pixi run typecheck`, and `pixi run docs-build`. Clear `TMUX` and `TMUX_PANE` before tmux tests and use only explicitly isolated servers. Record outcomes and any unrelated failures.
- [x] 6.2 Repeat the six issue #110 cases under owner-only `tmp/<purpose>/` using `scripts/agents/test-fixtures/fixture.py`, Kimi Code, `cloud-api`, `deepseek-flash`, and an explicitly selected external credential file. Use unattended manager Web and service fixtures, fresh IDs, separate registries, `--tmux-server new`, a detached gateway, and no DSH override or prompts. Require healthy, connected initial state in every trial.
- [x] 6.3 Verify normal removal retires each agent and separate purge removes its record. Repeat both loss cases with the gateway alive and already exited. Verify `restart` restores availability without manual intervention and independent `stop` trials leave a usable stopped agent without server bootstrap. Capture sanitized exit codes, JSON outcomes, process checks, and registry states. Confirm all owned processes and private servers exit and remove private fixture material.

## Verification on 2026-12-24

The implementation passed `pixi run test` with 6,799 tests passing and 15 skipped. A focused run of 393 lifecycle, registry, cleanup, predecessor, manager, and fixture tests also passed. All 35 integration tests passed across `test_launch_profile_tmux_server.py`, `test_managed_agent_lifecycle_flow.py`, and `test_supervisor_process.py`. The runs cleared `TMUX` and `TMUX_PANE` and used isolated tmux servers.

Ruff formatting checks, `pixi run lint`, `pixi run typecheck` (630 source files), `pixi run docs-build`, and strict OpenSpec validation passed. The docs build reported an unrelated missing anchor for `../cccc.md#discover-and-select-a-group` in `reference/gateway/contracts/protocol-and-state.md`.

All 24 unattended Kimi Code trials used the `cloud-api` fixture and `deepseek-flash` without model prompts or a DSH home override. All 16 Web and service recovery trials restored the ID, home, memory, and socket with a fresh generation and one healthy listener. Separate trials covered retirement, purge, forced removal, healthy restart, and a deliberately rejected chat selection. Both the installed CLI and fixture wrapper returned exit 1 for that rejection. Retry succeeded. All 24 private servers exited and the private fixture material was removed.
