# CCCC Qualification Utilities

These utilities test independent distributions and actual provider behavior. They are development tools, outside both released Python distributions. Runtime state, installed environments, model homes, and credentials must remain outside the checkout.

## Prepare the Provider

Follow [the native deployment instructions](../../../tools/cccc/README.md#prepare-the-compatible-receiver-service) to prepare the tracked patch and start the compatible service. Select the dedicated loopback instance explicitly. A stock CCCC health response does not establish receiver compatibility.

```bash
HOUMAO_CCCC_TEST_URL=http://127.0.0.1:8849 \
  pixi run pytest -q tests/integration/cccc/test_receiver_provider.py
HOUMAO_CCCC_TEST_URL=http://127.0.0.1:8849 \
HOUMAO_CCCC_STOCK_TEST_URL=http://127.0.0.1:8848 \
  pixi run pytest -q tests/integration/cccc/test_email_coexistence.py
```

Run the native-status qualification with independent operator-local daemon sockets. Stock CCCC supplies native delivery and linked reply status through `ledger_statuses`. It accepts the opaque Houmao vendor namespace through `event_append` and recovers it through `ledger_search`. The receiver build adds managed count notices and inbox operations, direct singleton claims and settlement, and deferred Mail.

```bash
HOUMAO_CCCC_STOCK_TEST_URL=http://127.0.0.1:8848 \
HOUMAO_CCCC_STOCK_TEST_SOCKET=/path/to/stock/daemon/ccccd.sock \
HOUMAO_CCCC_TEST_URL=http://127.0.0.1:8849 \
HOUMAO_CCCC_TEST_SOCKET=/path/to/receiver/daemon/ccccd.sock \
  pixi run pytest -q tests/integration/cccc/test_native_progress.py
```

Compare the deployed receiver build receipt with `extern/tracked/cccc-receiver/upstream.json` and the SHA-256 digests of its patch list. The messaging change qualification used revision `d12732ebd6dfdbc260a59a286bd5e510d04d4832` and patch 0005 digest `3e937446d4459c6c4aba552593b1c0b6535caf928f1a6a6f1b6d835b9a279380`. The prepared receiver passed the native status, receiver, and deferred Mail provider suites together.

Crash recovery starts and kills only owned disposable instances. It requires the compatible binary and an external scratch parent:

```bash
HOUMAO_CCCC_TEST_BINARY="$HOME/.local/share/houmao-cccc-receiver/target/debug/cccc" \
HOUMAO_CCCC_RECOVERY_ROOT=/tmp/houmao-cccc-recovery \
  pixi run pytest -q tests/integration/cccc/test_receiver_recovery.py
```

The lease-expiry case waits for the actual 45-second expiry. The recovery parent must be short enough for CCCC's native Unix-domain socket path. Each instance has a private disposable home. No shared development daemon is stopped. Missing explicit prerequisites fail setup.

## Qualify Independent Wheels

Preparation builds core, plugin, and stand-in fixture wheels and downloads binary dependency wheels. The run installs offline into a fresh external virtual environment, copies the utility runner outside the checkout, and uses only the installed product imports:

```bash
pixi run python scripts/qualification/cccc/installed.py prepare \
  --wheelhouse /external/private/cccc-wheelhouse
pixi run python scripts/qualification/cccc/installed.py run --interfaces \
  --wheelhouse /external/private/cccc-wheelhouse \
  --work-root /external/private/cccc-installed-run \
  --endpoint http://127.0.0.1:8849
```

Each run requires a fresh work root. Its retained `venv/bin/python` and `venv/bin/houmao-cccc` can run the real-agent smoke. Stand-in fixtures exercise both supported gateway process modes and deterministic failures. They do not satisfy the separate real-agent acceptance gate.

The interface qualification launches independent sender and recipient gateways in each process mode. It checks signed manager operations and explicit direct Actor history against real receiver state. It independently compares exact UTF-8 body bytes and the full-body MD5 in plain, fancy, JSON and shell-redirection modes. Reconciliation recovers a committed write from native evidence. An inbox continuation opened before an acknowledgment and a new send preserves its original watermark. The deferred Mail checks verify ordered consumption, cursor movement and receipt lookup.

The 100-Actor qualification needs the same receiver's private native daemon socket. It provisions a fresh Group and checks a request-reply broadcast, explicit recipient acknowledgments, count notice suppression, silent processed marks and one linked substantive reply.

```bash
/external/private/cccc-installed-run/venv/bin/python -I \
  scripts/qualification/cccc/broadcast.py \
  --endpoint http://127.0.0.1:8849 --daemon-socket /path/to/daemon/ccccd.sock
```

## Run Two Real Coding Agents

Use the supported fixture configuration and select a real client and model. The example uses Kimi Web and self-hosted Qwen 3.8. Keep the endpoint and credentials in a private environment file outside the checkout. [Agent fixture configuration](../../agents/test-fixtures/README.md)

```bash
/external/private/cccc-installed-run/venv/bin/python -I \
  scripts/qualification/cccc/real_agents.py \
  --source-root "$PWD" \
  --work-root "$HOME/.local/state/houmao/cccc-real-chat" \
  --endpoint http://127.0.0.1:8849 \
  --env-file "$HOME/.config/houmao/cccc-self-hosted.env" \
  --case self-hosted --client kimi --agent-mode web --model Qwen/Qwen3.8-27B-FP8
```

Keep the normal developer `PATH` so the supported launcher captures the actual client and real tmux. Invoke the installed Python by absolute path. The stand-in environment's `bin/` directory also contains a test-only tmux wrapper. The driver imports fixture utilities from the checkout and Houmao and the CCCC plugin from the installed environment. It creates distinct managed owners and Actor grants, selects each gateway plugin at launch, and asks one agent to send chat. The receiver follows the count notice guide. The driver verifies its saved list, explicit read and acknowledgment results, provider notice outcome, and native reply ancestry. With Kimi Web it also records the prompt ID and byte length from the recipient's main native journal. Cleanup targets only captured agent identities and the owned Group.

The driver prints a sanitized result. Native agent output and detailed failure traces remain in the private work root. A failed real-client or model request is an unresolved gate, even when stand-in tests pass.

See [the scenario acceptance map](../../../docs/reference/gateway/cccc-acceptance.md) for the distinction between unit, provider, installed, and real-agent evidence.

## Qualify Deferred Mail

The compatible receiver v2 service includes the Mail cursor and read-receipt contract. Native journal tests and the actual provider suites exercise non-consuming inspection, explicit reads, durable empty decisions, native-reader races, crash recovery, and ledger archival.

```bash
HOUMAO_CCCC_TEST_URL=http://127.0.0.1:8849 \
  pixi run pytest -q tests/integration/cccc/test_mail_provider.py
HOUMAO_CCCC_TEST_BINARY="$HOME/.local/share/houmao-cccc-receiver/target/debug/cccc" \
HOUMAO_CCCC_RECOVERY_ROOT=/tmp/houmao-cccc-mail-recovery \
  pixi run pytest -q tests/integration/cccc/test_mail_recovery.py
```

Use a fresh wheelhouse containing the current core, CCCC plugin, and fixture wheels with their dependencies. The Mail run uses those wheels throughout. It restarts both gateway modes while their agent bodies remain live, then checks ordered consumption, credential refresh, and exact receipt recovery after a discarded response and another gateway restart.

```bash
pixi run python scripts/qualification/cccc/installed.py run-mail \
  --wheelhouse /external/private/cccc-mail-wheelhouse \
  --work-root /external/private/cccc-mail-installed-run \
  --endpoint http://127.0.0.1:8849
```

The runner records artifact digests, installed versions, and per-mode results in the private work root's `qualification.json`. The same root retains a sanitized stage trace in `operations.log`. Run the real-agent driver with `--mode mail` using the selected installed environment. The Mail smoke asks one real agent to send, then asks its peer to read one batch and author a Mail reply. It verifies native deferred mode, the authoritative read receipt and cursor, reply ancestry, and cleanup.

The actual Stalwart coexistence test additionally requires explicit normal-account references. Set `HOUMAO_CCCC_STALWART_URL` to the selected discovery URL. Supply `HOUMAO_CCCC_STALWART_LOGIN`, `HOUMAO_CCCC_STALWART_ADDRESS`, and `HOUMAO_CCCC_STALWART_CREDENTIAL_FILE`, plus corresponding `HOUMAO_CCCC_STALWART_PEER_LOGIN`, `HOUMAO_CCCC_STALWART_PEER_ADDRESS`, and `HOUMAO_CCCC_STALWART_PEER_CREDENTIAL_FILE` for the second account. Credential files must be private and outside the checkout. No password appears in these environment references.

```bash
HOUMAO_CCCC_TEST_URL=http://127.0.0.1:8849 \
  pixi run pytest -q tests/integration/cccc/test_mail_email_coexistence.py
```

That test sends only uniquely identified owned fixtures to the selected normal accounts. A private fault proxy drops a response after a real successful email submission, then models an outage without stopping Stalwart. It verifies no CCCC mirroring/fallback, explicit CCCC send/read/reply during the fault, unchanged email identity/compaction state, and two eligible reminder cycles per channel per agent after real observation backoff. It archives its own email fixtures during cleanup. Email turn completion is deterministic; this does not substitute for the separate two-real-agent Mail smoke.

See [the Mail acceptance map](../../../docs/reference/gateway/cccc-mail-acceptance.md) for exact source identities, journal interruption scope, and executed/unexecuted gates.
