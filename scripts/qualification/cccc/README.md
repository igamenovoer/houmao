# CCCC Qualification Utilities

Run these development tools from the project root through Pixi. Use private purpose-specific ignored `tmp/` directories for disposable services and installed environments. Keep reusable model credentials outside the checkout. Each helper owns its daemon, sockets, agent identities and cleanup. No shared CCCC or localhost tmux service is stopped.

## Qualify Stock Native IPC

Select an unmodified binary explicitly. The native fixture records the executable SHA-256 and actual `ping` beside its daemon log under `tmp/cccc-stock/s-*`. The baseline is v0.4.85 at `e18ce4ec257686f8cc64dd433abcceb3d5b05c81`. On ARM64, use an unmodified native build or select an explicit user-mode emulator for a different release architecture. To exercise the x86-64 release, set `HOUMAO_CCCC_QEMU` to the absolute path of `qemu-x86_64` and `QEMU_LD_PREFIX` to its x86-64 sysroot. Keep `HOUMAO_CCCC_STOCK_BINARY` pointed at the release executable so provenance records its actual hash.

```bash
HOUMAO_CCCC_STOCK_BINARY=/absolute/path/to/cccc \
  pixi run pytest -q tests/integration/cccc/test_stock_native.py
```

This suite verifies passive Actors, exact native messaging and replies, live streams, Mail cursors, lifecycle and recreation, plus 99 independent ACKs and processing reports. The broadcast case restores service state and verifies one native linked reply with no extra chat. Native checks establish daemon behavior. HTTP authentication has its own integration tests.

## Qualify Installed Wheel

The runner builds the `Houmao` wheel (which bundles `houmao` and `houmao_cccc`) and installs it in an isolated target. Docker clients use this target and a read-only mount of the managed Python environment for dependencies. The daemon and gateway run on the trusted host. The client containers receive no native socket or daemon installation.

```bash
pixi run python scripts/qualification/cccc/installed.py prepare \
  --wheelhouse "$PWD/tmp/cccc-installed/wheelhouse"
pixi run python scripts/qualification/cccc/installed.py run \
  --wheelhouse "$PWD/tmp/cccc-installed/wheelhouse" \
  --binary /absolute/path/to/cccc
```

Run the combined suite with the same installed artifacts and native executable.

```bash
unset TMUX TMUX_PANE
HOUMAO_CCCC_WHEELHOUSE="$PWD/tmp/cccc-installed/wheelhouse" \
HOUMAO_CCCC_STOCK_BINARY=/absolute/path/to/cccc \
  pixi run pytest -q tests/integration/cccc
```

The deployment checks cover distinct OS accounts and private native storage, authenticated remote HTTPS, profile send/read/reply/ACK/Mail, service outages and restored receipts. The managed plugin checks exercise both ordinary client behavior and supervised notice outcomes. An unavailable Docker daemon or missing prerequisite is an unexecuted gate.

## Qualify Real Managed Agents

Use an explicit fixture model and external private environment. Choose a short, fresh, owner-private run directory so its tmux socket paths fit the Unix limit. The driver provisions one stock daemon and shared service, enrolls separate managed clients and launches the selected real coding agents through the maintained fixture. It records private native journals and safe outcome summaries and stops only captured test identities.

```bash
unset TMUX TMUX_PANE
pixi run python scripts/qualification/cccc/real_agents.py \
  --binary /absolute/path/to/cccc \
  --run-root "$PWD/tmp/cccc-real-01" \
  --env-file /absolute/private/model.env \
  --case cloud-api --client kimi --model deepseek-flash --timeout 300
```

Both chat and deferred Mail require actual agent-authored exchanges. A count prompt establishes notification only. Explicit retrieval, ACK, native reply ancestry, Mail mode and cursor movement require their own evidence. Model service failures and missed runtime prerequisites leave acceptance pending. A short model smoke does not establish the complete [timed CUDA cooperation case](../../../tests/instructional/agent-cccc-cuda-coop/README.md).

## Historical Receiver Evidence

Earlier receiver grants, direct batch claims and raw progress appends belong to the patched v0.4.56 deployment. Their semantics and original qualification remain available in the [historical protocol](https://github.com/igamenovoer/houmao/blob/1ed5f363626370df78748f114c8dbbc3fd1287da/extern/tracked/cccc-receiver/PROTOCOL.md) and the [chat](../../../docs/reference/gateway/cccc-acceptance.md) and [Mail](../../../docs/reference/gateway/cccc-mail-acceptance.md) acceptance maps. They do not establish compatibility with the new service.

## Administration Provisioning

Fixtures now start with deployment-only YAML or `ServiceConfig` settings. The running admin API verifies each passive Actor binding and enrolls only public client keys. Drivers select grants from `service_protocol.actions_for(client_type)`. They generate private client signers locally and combine returned public descriptors with those signers. They do not import local enrollment registry writers.

The real-agent driver deliberately starts an isolated open listener, provisions bindings and managed clients over loopback, and leaves no shared deployment exposed. Protected startup and roster transitions are covered by the administration unit and HTTP tests. For deployed services seed initial public keys before publication using the [startup example](../../../examples/cccc-gateway/README.md).

Retain startup YAML and the full private SQLite state with its sibling installation marker for restart checks. The generated `service.json` is a public-identity snapshot with private local paths and must remain owner-private. Changing it cannot rotate service identity or alter enrollments.

For the authorized Kimi Code DeepSeek Flash fixture, select `--case cloud-api --client kimi --model deepseek-flash --agent-mode headless` and an explicit external private `--env-file`. Clear `TMUX` and `TMUX_PANE` first. The driver requests a new isolated tmux server for every fixture run. Report actual exchange and Mail results, along with any failed or unexecuted checks, using sanitized evidence.

## Gateway Administration Qualification on December 23, 2026

The ARM64 host ran the supplied x86-64 CCCC v0.4.85 release under QEMU 10.0.13. The executable matched the archive member byte for byte, with SHA-256 `e1a02d08b44cf4652b4143e2358c6f6e2cf41ddcee3b178a4db6ffbbf04fd636`. The private daemon reported IPC v1 and event streaming. The reference checkout identified tag `v0.4.85` at `e18ce4ec`.

The [combined suite](../../../tests/integration/cccc/) passed all 33 tests. Its four installed deployment and managed cases also passed through [the wheel runner](installed.py) with Houmao 3.2.4 and houmao-cccc 0.4.0. The checks covered seeded startup, live provisioning, a separate client UID, container HTTPS with a verified certificate, restart, and chat and Mail reconciliation. The stock broadcast retained 99 independent acknowledgments and one linked reply. A separate clean virtual environment installed both wheels with their dependencies and passed `pip check`.

The [real-agent driver](real_agents.py) used the development environment and two Kimi Code 2.10.1 headless clients with `cloud-api` and `deepseek-flash`. The successful run verified a 271-byte count notice, body retrieval, acknowledgment, a linked chat reply, deferred Mail consumption, cursor movement and a linked Mail reply. An earlier run stalled after two headless events appeared on one JSON line. A fresh run with command output redirected to private files passed. Both runs stopped their owned agents, isolated tmux servers, gateway and daemon. The underlying headless event writer was unchanged.
