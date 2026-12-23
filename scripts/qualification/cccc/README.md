# CCCC Qualification Utilities

Run these development tools from the project root through Pixi. Use private purpose-specific ignored `tmp/` directories for disposable services and installed environments. Keep reusable model credentials outside the checkout. Each helper owns its daemon, sockets, agent identities and cleanup. No shared CCCC or localhost tmux service is stopped.

## Qualify Stock Native IPC

Select an unmodified binary explicitly. The native fixture records the executable SHA-256 and actual `ping` beside its daemon log under `tmp/cccc-stock/stock-*`. The baseline is v0.4.85 at `e18ce4ec257686f8cc64dd433abcceb3d5b05c81`. On ARM64, build that unmodified revision with its supported native Rust toolchain and record the resulting digest.

```bash
HOUMAO_CCCC_STOCK_BINARY=/absolute/path/to/cccc \
  pixi run pytest -q tests/integration/cccc/test_stock_native.py
```

This suite verifies passive Actors, exact native messaging and replies, live streams, Mail cursors, lifecycle and recreation, plus 99 independent ACKs and processing reports. The broadcast case restores service state and verifies one native linked reply with no extra chat. Native checks establish daemon behavior. HTTP authentication has its own integration tests.

## Qualify Independent Wheels

The runner builds core and optional wheels, then exercises them in containers with independently installed dependencies. Docker must be available. The daemon and gateway run on the trusted host. The client containers receive no native socket or daemon installation.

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

Use an explicit fixture model and external private environment. The driver provisions one stock daemon and shared service, enrolls separate managed clients and launches the selected real coding agents through the maintained fixture. It records private native journals and safe outcome summaries and stops only captured test identities.

```bash
pixi run python scripts/qualification/cccc/real_agents.py \
  --binary /absolute/path/to/cccc \
  --run-root "$PWD/tmp/cccc-real/fresh-run" \
  --env-file /absolute/private/model.env \
  --case cloud-api --client kimi --model MODEL_KEY --timeout 300
```

Both chat and deferred Mail require actual agent-authored exchanges. A count prompt establishes notification only. Explicit retrieval, ACK, native reply ancestry, Mail mode and cursor movement require their own evidence. Model service failures and missed runtime prerequisites leave acceptance pending. A short model smoke does not establish the complete [timed CUDA cooperation case](../../../tests/instructional/agent-cccc-cuda-coop/README.md).

## Historical Receiver Evidence

Earlier receiver grants, direct batch claims and raw progress appends belong to the patched v0.4.56 deployment. Their semantics and original qualification remain available in the [historical protocol](https://github.com/igamenovoer/houmao/blob/1ed5f363626370df78748f114c8dbbc3fd1287da/extern/tracked/cccc-receiver/PROTOCOL.md) and the [chat](../../../docs/reference/gateway/cccc-acceptance.md) and [Mail](../../../docs/reference/gateway/cccc-mail-acceptance.md) acceptance maps. They do not establish compatibility with the new service.
