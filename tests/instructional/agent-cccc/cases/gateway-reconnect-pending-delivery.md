# Read Pending CCCC Chat After Gateway Reattachment

A managed recipient keeps its CCCC binding and native conversation across gateway reattachment. A message stored while the gateway is detached stays in the provider inbox. The replacement gateway issues a fresh count notice when the same agent can receive it.

## Run

Use a fresh Group and healthy agents from the [suite launch](../README.md#launch). Put `cobalt` in Agent B’s `shared-note.txt`. Set a fresh neutral marker as `TOKEN`. Run every command against the same `RUN_META`.

```bash
CASE_EVIDENCE="$EVIDENCE/gateway-reconnect-pending-delivery"
mkdir -p "$CASE_EVIDENCE"
lab() {
  local subcommand="$1"
  shift
  pixi run python "$BUNDLE_ROOT/helpers/cccc_lab.py" "$subcommand" \
    --run-meta "$RUN_META" "$@"
}
lab doctor > "$CASE_EVIDENCE/before.json"
lab detach --role b > "$CASE_EVIDENCE/detached.json"
lab prompt --role a \
  --prompt "Send a CCCC request_reply asking your peer to read shared-note.txt and reply with its word and the marker $TOKEN. Ask them to save their actual chat inbox, chat details and chat ack results as cccc-inbox.json, cccc-detail.json and cccc-ack.json. Finish after sending." \
  > "$CASE_EVIDENCE/stored.json"
lab scan --role b --token "$TOKEN" --expect absent > "$CASE_EVIDENCE/detached-native.json"
lab attach --role b > "$CASE_EVIDENCE/attached.json"
lab verify-inbox --token "$TOKEN" --reply-contains cobalt > "$CASE_EVIDENCE/reconciled.json"
lab doctor > "$CASE_EVIDENCE/after.json"
```

Compare Doctor runs for the same Actor registration, binding ID, and native body identity. Verify one native count notice and a bounded read of the original stored event. Require an explicit acknowledgment and an exact-parent reply through the replacement gateway.
