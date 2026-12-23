# Connect Clients Through the CCCC Gateway

Install the optional `houmao-cccc` wheel on the CCCC host and each client. Start an unmodified CCCC daemon with an explicit home. Select a Group and a distinct passive, disabled `custom` Actor for each owner. Its command must be empty and it must have no native runtime or session. Verify this posture using the stock qualification tests before deployment.

Run `houmao-cccc-gateway --config /absolute/private/service.json` under the trusted CCCC service account. The service uses the daemon's private Unix socket. Operators control socket, CCCC home and Web listener access. Houmao does not change those permissions or guarantee protection from direct native access. Agents may use separate local OS accounts or connect from other hosts and containers. Clients need only the authenticated service endpoint.

The private service JSON has `schema_version: 1`, `service_id`, a base64 raw Ed25519 `private_key`, absolute `cccc_home` and `state_dir`, `host`, `port`, optional `base_path` (such as `/team`), `bindings` and `enrollments`. Each binding has `binding_id`, `agent_id`, `group_id`, `group_generation`, `actor_id` and `actor_generation`. Obtain generations from the stock daemon. Begin with an empty enrollment list. Keep the file mode `0600`. Generate keys through the installed `cryptography` library and never print private keys to a shared log.

Enroll a client locally using exact operation grants. This writes a private credential file and updates the service enrollment registry. The service reloads enrollment changes on requests and during streams.

```bash
houmao-cccc-gateway --config /absolute/private/service.json \
  --enroll researcher-cli --binding researcher --principal researcher \
  --client-type standalone --endpoint https://cccc.example/team \
  --action binding --action capabilities --action members \
  --action chat.send --action chat.reply --action chat.history \
  --action chat.inbox.status --action chat.inbox.list --action chat.inbox.details \
  --action chat.inbox.ack --action chat.handle --action chat.reconcile \
  --credential-output /absolute/private/researcher.json
```

A standalone profile uses schema version 2 with the service selection and an absolute `credential_ref`. See the [package guide](../../packages/houmao-cccc/README.md) for profile commands. Give managed plugins separate enrollments with the required notice, lease and progress actions. Give recovery operators separate `operator` enrollments. Each credential grants its exact action set. A standalone client cannot acquire managed notification authority.

```bash
houmao-cccc-gateway --config /absolute/private/service.json --revoke researcher-cli
```

The credential contains the pinned service public key and a client signing key. Rotate a key with `houmao-cccc-gateway --config /absolute/private/service.json --rotate researcher-cli --endpoint https://cccc.example/team --credential-output /absolute/private/replacement.json`. Securely deliver the replacement, then update the private credential reference. Rotation preserves the active enrollment, principal and grants. A revoked enrollment cannot rotate. Existing proofs and subscriptions lose authority on rotation. Binding or service identity changes require explicit restart and rebinding. Back up service state, its sibling installation marker and operator configuration consistently. Keep the marker with the installation when restoring state. Missing state requires recovery rather than replay.

Select the plugin at managed launch with the same owner ID and a private credential reference in [plugins.yaml](plugins.yaml). Managed clients retain their normal agent gateway authentication. Anonymous admission by an open agent gateway does not authorize acting through the CCCC service.

```bash
houmao-mgr project agents launch --profile "$PROFILE" --agent-id "$OWNER" --plugins-config "$PLUGINS"
houmao-mgr agents self chat members
```

Use verified HTTPS for remote clients and configure the deployment CA when needed. A TLS reverse proxy must preserve the configured `base_path` prefix when forwarding requests. The service's proof target must match the externally configured path. Numeric loopback HTTP still requires signed authentication and the pinned service key. Clients refuse redirects and remote plaintext. The daemon socket remains private beside the service in either topology.

For a Mail read with an unknown outcome, inspect the original receipt and current cursor before taking recovery action. An operator must verify that the original request can no longer execute. Enroll a separate `operator` profile with `binding` and `mail.recover` permissions. Release only the reviewed original operation at the observed current cursor.

```bash
houmao-cccc-gateway --recover "$OPERATION_ID" --profile recovery --expected-cursor "$CURRENT_CURSOR"
```

Recovery preserves the old unknown decision and moves no native cursor. A new consuming read needs a fresh operation ID.
## Select Action Grants

Use the same service identity, owner and binding for a managed plugin and its standalone profile. Generate a different enrollment ID and key for every client. The local operator repeats `--action` for each selected RPC.

| Purpose | Actions |
| --- | --- |
| Basic client selection | `binding`, `capabilities`, `members` |
| Chat | `chat.send`, `chat.reply`, `chat.history`, `chat.inbox.status`, `chat.inbox.list`, `chat.inbox.details`, `chat.inbox.ack`, `chat.reconcile`, `chat.deliveries`, `progress.status` |
| Standalone handles | `chat.handle` for chat and `mail.handle` for Mail |
| Managed intake | `lease.acquire`, `lease.renew`, `lease.release`, `lease.notice.next`, `lease.outcome`, `chat.notice.start`, `chat.notice.settle`, `chat.retry`, `progress.observations` |
| Managed push | `lease.stream` in addition to managed intake |
| Deferred Mail | `mail.send`, `mail.reply`, `mail.peek`, `mail.cursor`, `mail.history`, `mail.read`, `mail.read-receipts` |
| Reviewed recovery | `binding` and `mail.recover` on an independent operator enrollment |

Each agent gateway authenticates its own callers separately. A profile selects the public service base URL, for example `https://cccc.example/team`. If you copied an agent URL ending in `/v1/plugins/cccc`, select the CCCC gateway's published base URL instead. Keep the service's native socket path in the trusted domain.

Save the profile below as an owner-private `researcher.json` in `$XDG_CONFIG_HOME/houmao/cccc/profiles` or `~/.config/houmao/cccc/profiles`. Copy the public descriptor fields from the enrolled credential. Keep the referenced signing credential in a separate private directory.

```json
{
  "schema_version": 2,
  "agent_id": "researcher",
  "endpoint": "https://cccc.example/team",
  "service_id": "REPLACE_WITH_SERVICE_ID",
  "binding_id": "researcher",
  "group_id": "REPLACE_WITH_GROUP_ID",
  "group_generation": "REPLACE_WITH_GROUP_GENERATION",
  "actor_id": "REPLACE_WITH_ACTOR_ID",
  "actor_generation": "REPLACE_WITH_ACTOR_GENERATION",
  "credential_ref": "/absolute/private/researcher.json"
}
```

Run `houmao-cccc --profile researcher discovery` to verify the service and binding. The service transport is version 1. The plugin SDK and operation result schema each use version 2. Native readiness requires a successful read-only IPC probe and the verified registration. A plugin entry point alone establishes installation only.
