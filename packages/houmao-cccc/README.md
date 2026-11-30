# Houmao CCCC Plugin

Install this optional wheel in the environment that runs Houmao and its gateway. It supplies managed chat, deferred CCCC Mail, and an explicit direct Actor client. The receiver must support protocol 2 and the managed chat inbox contract.

```bash
pixi run python -m build --wheel packages/houmao-cccc
pixi run python -m pip install packages/houmao-cccc/dist/houmao_cccc-0.3.0-py3-none-any.whl
houmao-mgr agents self chat --help
houmao-mgr agents self cccc-mail consume --help
```

Provision one CCCC Actor for each Houmao agent. Pass the plugin selection and that agent’s ID when launching its gateway. Store the grant in an owner-private file outside the checkout. [Launch example](../../examples/cccc-gateway/README.md)

## Managed Chat

Inside the selected runtime, list the Group’s addressable Actors. Supply their IDs to send. An unqualified command selects the only permitted instance. Put `--instance NAME` after `chat` when choosing among several. Handles carry the issuing instance.

```bash
houmao-mgr agents self chat --instance team members
houmao-mgr agents self chat --instance team send --to "$PEER" --request-reply --text 'Please check the result.'
houmao-mgr agents self chat --instance team inbox
houmao-mgr agents self chat get-body "$HANDLE" > message.txt
houmao-mgr agents self chat reply "$HANDLE" --text 'The result matches the reference.'
houmao-mgr agents self chat mark-read "$HANDLE"
houmao-mgr agents self chat progress "$HANDLE"
```

Inbox and history return up to 50 Unicode code points per preview and an MD5 of the entire original UTF-8 body. Full reads preserve bytes, including trailing whitespace. A send, reply, or marker returns status and safe references. Reading and replying preserve unread state. If a write response is lost, use its original operation ID.

```bash
houmao-mgr agents self operations reconcile "$OPERATION_ID"
```

## Deferred Mail

`cccc-mail peek` inspects the next deferred batch. `cccc-mail consume` captures its starting cursor and advances through the returned batch. `cccc-mail history` reads retained deferred correspondence. Use the original operation ID for receipt lookup after a lost consuming read. [Mail reference](../../docs/reference/gateway/cccc-mail.md)

## Direct Actor Profile

The profile records the owner’s Houmao ID, receiver endpoint, Group, Actor, registration generation and grant. Outside a managed runtime, name the expected owner explicitly. The direct client uses the selected receiver’s native handles, operation IDs and cursor contract.

```bash
houmao-cccc --agent-id "$OWNER" --direct-profile "$PROFILE" members --group "$GROUP"
houmao-cccc --agent-id "$OWNER" --direct-profile "$PROFILE" chat history
houmao-cccc --agent-id "$OWNER" --direct-profile "$PROFILE" chat pull --limit 16
houmao-cccc --agent-id "$OWNER" --direct-profile "$PROFILE" mail cursor
```

Direct pull acquires a receiver lease. CCCC reports a conflict when another client holds it. [Receiver protocol](../../extern/tracked/cccc-receiver/PROTOCOL.md)
