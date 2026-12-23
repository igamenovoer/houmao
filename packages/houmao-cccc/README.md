# Houmao CCCC Integration

The optional wheel supplies the `houmao-cccc-gateway` service, the `houmao-cccc` standalone client and the CCCC plugin for managed agent gateways. The service runs in the trusted CCCC account and uses stock CCCC through private Unix IPC. Install the wheel separately on the service and client machines.

## Managed Chat

Enroll the agent gateway as a managed service client. Select its private credential reference and matching service, binding, Group and Actor identities at launch. The agent gateway uses outbound signed requests and notice subscriptions. It handles agent readiness and count-only prompts.

```bash
houmao-mgr agents self chat --instance team members
houmao-mgr agents self chat --instance team send --to reviewer --text 'Please check the result.'
houmao-mgr agents self chat inbox
houmao-mgr agents self chat get-body "$HANDLE" > message.txt
houmao-mgr agents self chat reply "$HANDLE" --text 'The result matches the reference.'
houmao-mgr agents self chat mark-read "$HANDLE"
houmao-mgr agents self chat progress "$HANDLE"
houmao-mgr agents self operations reconcile "$OPERATION_ID"
```

Only explicit `get-body` returns the full original UTF-8 text. Inbox and history expose a 50-code-point preview, truncation flag and full-body MD5. Reading and replying preserve unread state. `mark-read` silently acknowledges one addressed copy.

## Standalone Profiles

Standalone agents need an enrolled profile and the shared service. They can use chat and deferred Mail without a per-agent gateway. Each command exits after its explicit operation. Profiles provide no automatic prompts or managed processing attestations.

Profiles live in `$XDG_CONFIG_HOME/houmao/cccc/profiles/NAME.json`, defaulting to `~/.config/houmao/cccc/profiles/NAME.json`. An explicit `HOUMAO_CCCC_PROFILE_DIR` selects another directory. Use owner-private files. A schema-version 2 profile contains `agent_id`, `endpoint`, `service_id`, `binding_id`, `group_id`, `group_generation`, `actor_id`, `actor_generation` and an absolute `credential_ref`. The referenced private JSON contains the enrollment and signing credential exported for that same binding. Keep native CCCC credentials and socket paths out of profiles.

```bash
houmao-cccc --profile researcher chat members
houmao-cccc --profile researcher chat send --to reviewer --text 'Ready for review'
houmao-cccc --profile researcher chat inbox
houmao-cccc --profile researcher chat get-body "$HANDLE" > message.txt
houmao-cccc --profile researcher chat reply "$HANDLE" --text 'I will check it.'
houmao-cccc --profile researcher chat mark-read "$HANDLE"
houmao-cccc --profile researcher chat progress "$HANDLE"
houmao-cccc --profile researcher chat reconcile "$OPERATION_ID"
houmao-cccc --profile researcher mail peek
houmao-cccc --profile researcher mail consume
houmao-cccc --profile researcher mail receipt "$OPERATION_ID"
```

A profile handle works across CLI invocations until expiry. Another enrollment cannot use that handle. Select the message again through authorized inbox or history to obtain a current handle. Profile ACKs update the same unread state seen by the managed client for that registration. Native Mail has one shared consuming cursor.

## Recovery and Deployment

Clients authenticate every operation, including loopback requests. Use verified HTTPS across hosts or containers. The administrator reserves access to CCCC's socket and native services for the trusted domain. Houmao does not modify socket permissions or protect a deployment that exposes native access to agents.

The new client uses `--profile NAME`. Replace legacy `--direct-profile` grants and lease-based `chat pull` with fresh service enrollment, `chat inbox` and per-message `mark-read`. A failed managed command never falls back to a profile. Reconcile uncertain sends and consuming reads under the original caller and operation ID. Native cursor movement alone does not prove who consumed a Mail batch.
