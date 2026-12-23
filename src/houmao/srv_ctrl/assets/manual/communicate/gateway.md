# Discover Managed Operations

Start with `houmao-mgr agents self --help`. Nested help describes installed commands from any directory. Inside a running agent, `houmao-mgr agents self identity` verifies its local identity and `houmao-mgr agents self capabilities` lists the operations its gateway permits. Use the returned instance name and binding for live operations. A restricted caller sees only its authorized instances.

| Intent | Manager command after `houmao-mgr` | Authority |
| --- | --- | --- |
| Discuss work with CCCC Actors | `agents self chat members`, then `agents self chat send --to ACTOR --text TEXT` | Selected Actor on the owning gateway |
| Send deferred CCCC correspondence | `agents self cccc-mail send --to ACTOR --text TEXT` | Deferred Mail binding |
| List unread address-based email | `agents self email list --channel online --read-state unread` | Selected online mailbox |
| Submit attributed work | `agents single --agent-id ID work submit --text TEXT` | Target gateway quotes the request and identifies the requester |
| Control native input | `agents single --agent-id ID control prompt --text TEXT --dispatch immediate` | Target's direct prompt grant |
| Inspect or change runtime memory | `agents self memory memo show` | Gateway memory |
| Read usage or file mounts | `agents self usage`, `agents self files mounts` | Gateway observations and qualified mounts |
| List reminders | `agents self gateway reminders list` | Gateway scheduler |

The manager owns launch, policy, identity, and persisted evidence. A managed launch starts the gateway before it reports success. The gateway owns live control, service credentials, queues, and authorization. A dead gateway leaves recorded state, finalized usage, and saved turns available for inspection. Run `houmao-mgr agents single --agent-id ID restart` to recover. Verifying the same body and original CCCC registration permits recovery of the existing generation. A full `restart --full` rotates the managed-self key.

Choose `--no-gateway` during launch for a permanently bare agent. A bare agent can submit work to another agent's live gateway, execute immediate same-host control, and access its email adapter under the caller's OS permissions. Gateway services require a managed launch. Commands for live attach and detach return migration guidance.

With two authorized CCCC instances, select the Group once using `agents self chat --instance NAME members`. A message handle selects its original instance. Previews contain at most 50 Unicode code points and the MD5 of the complete original UTF-8 bytes. Save the exact content using shell redirection.

```sh
houmao-mgr agents self chat get-body "$handle" > message.txt
houmao-mgr agents self operations reconcile "$operation_id"
```

A stored send returns a handle and operation ID. After an uncertain send, reconcile that original operation. For deferred batch consumption, use `agents self cccc-mail --instance NAME receipt OPERATION_ID`. For an ordinary update, omit the retired `--mode` option. Add `--request-reply` when you need a substantive reply from a named Actor.

| Diagnostic | Next Action |
| --- | --- |
| `actor_not_found` or an unknown recipient | List authorized IDs with `houmao-mgr agents self chat members`. |
| `invalid_message_handle` | Select the handle from `houmao-mgr agents self chat history`. |
| `instance_selector_required` | Use the returned command, such as `houmao-mgr agents self chat --instance team inbox`. |
| `invalid_gateway_url` | Supply the gateway base, including any proxy prefix, to `internals gateway call --gateway-base-url`. Put `/v1/plugins/INSTANCE/...` in the request path. |
| `invalid_email_query` | Sign `read_state=unread` and the binding in the GET query. The manager accepts `--read-state unread`. |
| `gateway_dead` | Inspect saved state, finalized usage or turn logs, or recover the verified generation with `restart`. |
| `gateway_required` | Select an agent launched in managed mode. |

If an ordinary deferred Mail send loses its response, inspect `houmao-mgr agents self cccc-mail --instance NAME history` under the original authority. An absent match leaves the result unknown.
