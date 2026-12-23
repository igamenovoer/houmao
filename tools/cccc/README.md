# Stock CCCC Development Tools

Deploy the optional `houmao-cccc-gateway` next to an unmodified stock CCCC daemon. Clients use the signed HTTP protocol without native socket access. Use the supported native operator tools to create Groups and passive Actors before binding them.

Start with YAML or CLI deployment settings and initial admin public keys as described in the [deployment example](../../examples/cccc-gateway/README.md). The service writes an output-only private `service.json`. Its SQLite database owns durable identity, access and coordination. Configuration contains no client registry or private signing key.

`stock_setup.py` binds existing Actors through the running admin API. It requires the trusted endpoint and service pin and never opens the daemon socket or service database. Select a local owner-private admin signer for a protected gateway. Omitting a signer works only when the verified admin roster is empty.

```bash
pixi run python tools/cccc/stock_setup.py \
  --endpoint https://cccc.example/team --service-id SERVICE_ID \
  --service-public-key SERVICE_PUBLIC_KEY --signer /absolute/private/admin.json \
  --group GROUP_ID --actor researcher=researcher
```

The service verifies passive membership, generations and ownership before committing each binding. The helper obtains a fresh revision for each mutation. A conflicting write fails and requires fresh inspection. It never creates an Actor or launches an agent. Enroll client public keys separately with the installed [admin client](../../packages/houmao-cccc/README.md). Generate each private client key on the client account and return only its public key to the administrator.

## Backup and Legacy Cutover

Stop the service before backing up its complete private state, all SQLite sidecars, sibling `.<state_dir_name>.installation` marker, deployment settings and matching native CCCC snapshot. Keep backups private. Restore the complete matched set. Never mix identities, installations or native generations. A missing database with a retained marker requires recovery.

Legacy combined JSON and unversioned databases fail with cutover guidance. Back them up before selecting a fresh directory. There is no automatic import. Start the new service with initial admin public keys, verify protected access, recreate bindings and enroll clients through HTTP. Reissue public pins and descriptors. Confirm inbox history boundaries and Mail cursors before resuming writes. Fresh state cannot recover old ACKs, receipts or uncertain decisions. Roll back using the earlier release and matched backup before resuming writes, or reconcile later native writes explicitly.

Use purpose-specific ignored `tmp/` directories for experiments. Do not share writable Pixi environments or test state. The [qualification guide](../../scripts/qualification/cccc/README.md) covers stock binary identity, installed wheels, separate accounts, verified HTTPS and explicit real-agent fixtures.
