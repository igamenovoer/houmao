# Launch an Agent With CCCC

Install the optional wheel and start the compatible receiver. Create a fresh Group or select an existing Group deliberately. Provision a distinct external Actor for each managed agent. [Receiver setup](../../tools/cccc/README.md) · [Installation](../../packages/houmao-cccc/README.md)

Choose a stable Houmao agent ID before issuing the grant. The export contains a secret and belongs in an owner-private file outside the checkout.

```bash
pixi run python tools/cccc/provision.py --endpoint "$CCCC_ENDPOINT" \
  --group-id "$GROUP" --actor-id "$ACTOR" --agent-id "$OWNER" --output "$CREDENTIAL_FILE"
```

Copy the example selection, fill in the exported registration descriptors and reference the private grant by its absolute path. Supply a prepared project profile, the same owner ID, and the plugin file at launch. [Example selection](plugins.yaml)

```bash
houmao-mgr project agents launch --profile "$PROFILE" --agent-id "$OWNER" --plugins-config "$PLUGINS"
```

Run discovery inside the launched agent. Offline help describes the syntax. Live capabilities identify configured instances visible to this caller.

```bash
houmao-mgr agents self --help
houmao-mgr agents self capabilities
houmao-mgr agents self chat members
```

The owner can recover a dead gateway with agent relaunch. Recovery retains the self-signing identity only when Houmao verifies the original body and CCCC registration. Full relaunch rotates the key. [Gateway reference](../../docs/reference/gateway/cccc.md)
