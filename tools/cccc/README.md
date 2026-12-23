# CCCC Development Tools

## Stock Daemon for the Shared Gateway

Deploy `houmao-cccc-gateway` in the daemon's trusted domain and configure an explicit absolute CCCC home with a private Unix descriptor. The service authenticates its own client enrollments and supplies the bound Actor identity over native IPC. Client accounts need no socket mount, CCCC home or native administration credential.

Provision distinct disabled `custom` Actors with empty commands and no linked runtime profile or native session. Qualify human targeting, broadcasts and Group lifecycle before using a candidate upstream version. CCCC can re-enable a human-targeted Actor and emit native wake failures for an empty command. The service suspends an enabled binding until the operator restores its passive state. It never starts, stops or reconfigures the Houmao body.

The administrator controls filesystem and network isolation of CCCC. Reserve the socket, CCCC home and service state for trusted accounts and restrict native Web/admin listeners. Houmao documents these recommendations without repairing native permissions or claiming to protect an accessible socket. A native caller able to open the socket can supply `by` outside Houmao's authentication checks.

Run the [isolated stock qualification](../../scripts/qualification/cccc/README.md#qualify-stock-native-ipc) against an explicitly selected unmodified binary. Retain the version, revision, executable digest and actual results. Historical qualification reports retain their original patched-build attribution.

### Prepare and Run the Stock Gateway

The optional wheel must be installed in the Pixi environment. First create the Group and passive Actors using stock CCCC's own operator interface. The setup helper performs only read-only native checks and writes a fresh owner-private service configuration. Each repeated `--actor` argument maps one logical owner to an existing Actor.

```bash
pixi run python tools/cccc/stock_setup.py \
  --cccc-home /absolute/private/cccc-home \
  --state-dir /absolute/private/cccc-gateway-state \
  --group GROUP_ID --actor researcher=ACTOR_ID \
  --output /absolute/private/cccc-gateway.json
```

Read the generated `binding_id` locally and enroll one client per credential. Select exact operation names from the package's capability reference and repeat `--action` for each allowed operation. Enroll managed and standalone clients separately. Transfer only that client's credential to its account through the administrator's private deployment channel.

```bash
pixi run houmao-cccc-gateway --config /absolute/private/cccc-gateway.json \
  --enroll researcher-cli --binding BINDING_ID --principal researcher \
  --client-type standalone --action binding --action capabilities \
  --action members --action chat.send --action chat.reply --action chat.history \
  --action chat.inbox.list --action chat.inbox.details --action chat.inbox.ack \
  --action chat.handle --action chat.reconcile --action chat.deliveries --action progress.status \
  --endpoint http://127.0.0.1:8850 \
  --credential-output /absolute/private/researcher-credential.json
pixi run houmao-cccc-gateway --config /absolute/private/cccc-gateway.json
```

A remote client uses the externally verified HTTPS base URL when enrolled. Put TLS termination in front of this listener and keep the native socket private. Keep the configured prefix intact. A numeric loopback HTTP endpoint still requires signed authentication.

### Back Up and Restore Service State

Stop the gateway service and wait for its process to exit before taking a backup of its private configuration and complete state directory, including SQLite sidecars and enrollment markers, plus the sibling `.<state_dir_name>.installation` continuity marker. Keep the backup private and pair it with a consistent native CCCC snapshot. Restart the same configuration after the backup. Keep the sibling marker with its matching state directory when restoring. A missing database with a surviving marker must report recovery required. Restoration uses the same service identity, installation, Group and Actor generations and the matching state snapshot. A profile or agent gateway backup alone cannot reconstruct acknowledged items or uncertain operation decisions.

After restoring, run a read-only binding/capability check and inspect outstanding operation receipts before permitting new writes. An interrupted Mail consume remains blocked until its original caller reconciles it or a separately authorized operator verifies the current cursor and releases the reservation. Never clear service state to recover from a failed read or infer a successful consume from cursor movement alone.
