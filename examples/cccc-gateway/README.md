# Deploy the Stock CCCC Gateway

Install `houmao` (`uv tool install houmao`) to obtain `houmao-cccc-gateway`, `houmao-cccc`, and the bundled `cccc` agent gateway plugin in one environment. Run the service under the trusted CCCC account. Select an absolute native home and a new private state directory. Startup accepts CLI settings alone or a strict YAML mapping. Explicit CLI fields override YAML fields. Repeated `--admin-key` arguments replace the YAML `admin_keys` list.

```yaml
cccc_home: /absolute/private/cccc
state_dir: /absolute/private/gateway-state
host: 127.0.0.1
port: 8850
base_path: /team
admin_keys:
  - principal: operator
    public_key: "ssh-ed25519 AAAA_REPLACE_WITH_REAL_PUBLIC_KEY"
```

```bash
houmao-cccc-gateway --config /absolute/private/gateway.yaml
```

The equivalent CLI launch uses the operator's existing public key. Keep private signing keys with their holders.

```bash
houmao-cccc-gateway --cccc-home /absolute/private/cccc \
  --state-dir /absolute/private/gateway-state --base-path /team \
  --admin-key "operator=$(cat /absolute/private/operator.pub)"
```

A valid seed protects the service before it accepts traffic. A fresh launch without seeds permits anyone who can reach the listener to use every admin resource, including enrolling their own clients. Such enrollment adds no administrator membership. First online admin registration requires possession proof for the proposed key. It protects all admin reads and writes immediately. Existing client grants, proofs, streams and leases continue. Removing the last admin immediately reopens administration.

A restart preserves the recorded roster. Repeated seeds never restore removed keys. A nonempty seed with a retained empty roster causes startup to fail. Deliberately restart without seeds and use first-key enrollment in a trusted environment if reopening was intended.

The generated `<state_dir>/service.json` contains effective settings and public service identity. Distribute the intended endpoint, service ID and public signing key through a trusted channel. The snapshot is output only. Editing it has no live effect. SQLite retains the private signer, access records and coordination history. Keep the state directory, SQLite sidecars and backups private.

Use the [remote administration guide](../../docs/reference/gateway/cccc.md#live-administration-and-enrollment) to create bindings for existing passive Actors, enroll client public keys and import descriptors with matching local signers. Each mutation requires the current `expected_revision`. Inspect state after a lost response before deciding whether to retry. Binding creation verifies native generations and captures the initial history boundary. Retirement disables dependent enrollments. Restoring the same owner and native registration preserves history and requires fresh enrollments.

Deploy verified HTTPS for remote clients and retain the configured base path. Numeric loopback HTTP also requires signed Actor requests. CCCC administration, Group creation and passive Actor creation remain the native operator's responsibility. Keep the private socket, native home and Web listener inaccessible to client accounts. Standalone profiles need only their selected endpoint, public descriptor and private local signing credential. Managed plugins need separate managed enrollments. Give recovery operators only reviewed recovery grants.

## Backup and Cutover

Stop the service and wait for its process to exit. Back up the complete private state directory, SQLite sidecars, sibling `.<state_dir_name>.installation` marker, startup YAML and a consistent native CCCC snapshot. Keep the matching identity and native generations together. Restore the complete matched set before restarting. Missing or corrupt authorization state requires recovery and never opens administration.

Legacy combined JSON and unversioned databases are rejected. There is no automatic import. Preserve the old private JSON and complete state before cutover. Select a fresh private directory, start the new service with initial admin keys, verify protected administration, then recreate bindings and enroll client public keys through the API. Redistribute the new service pin and descriptors. Check inbox boundaries, managed reception and Mail cursors before resuming traffic. A fresh deployment begins new Houmao coordination history and cannot reconstruct previous ACKs, receipts or uncertain decisions from native CCCC.

For rollback before writes resume, stop the new service and restore the earlier release with its matched backup. Reconcile native writes before rollback if traffic has resumed. Run one coordinator per installation. Keep old and new identities and snapshots separate.

See the [qualification procedures](../../scripts/qualification/cccc/README.md) for isolated stock IPC, installed-wheel and real-agent checks.
