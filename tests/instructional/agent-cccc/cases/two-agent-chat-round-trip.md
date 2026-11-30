# Two Agents Complete Work Through CCCC Chat

Two fixture-managed coding agents use CCCC to delegate one local read. The receiving agent wakes from a short count notice, explicitly opens the selected message, acknowledges it, and replies under the exact native event.

## Set Up

Use a fresh run from [the suite README](../README.md). Choose a receiver and gateway that advertise the chat inbox capability. Seed `shared-note.txt` in B's workspace with the single word `cobalt`. Prepare a fresh marker `TOKEN` and evidence directory for the handoff.

```bash
CASE_EVIDENCE="$EVIDENCE/two-agent-chat-round-trip"
mkdir -p "$CASE_EVIDENCE"

pixi run python "$BUNDLE_ROOT/helpers/cccc_lab.py" doctor \
  --run-meta "$RUN_META" > "$CASE_EVIDENCE/doctor.json"

pixi run python "$BUNDLE_ROOT/helpers/cccc_lab.py" delivery \
  --run-meta "$RUN_META" --role b --policy pull > "$CASE_EVIDENCE/delivery.json"
```

## Drive the Exchange

Ask A to discover its peer, send one `request_reply`, and finish the turn. B receives the count and command guide automatically. Give the marker only to A's operator prompt. B learns it from the body page.

```bash
pixi run python "$BUNDLE_ROOT/helpers/cccc_lab.py" prompt \
  --run-meta "$RUN_META" --role a \
  --prompt "Read cccc-brief.json and confirm the Group with members --group. Send one CCCC request_reply asking the peer to read shared-note.txt and reply with the file's single word and the marker $TOKEN. Ask the peer to save its actual chat inbox, chat details and chat ack results as cccc-inbox.json, cccc-detail.json and cccc-ack.json in its workspace. Use the verified managed houmao-cccc commands and finish after sending." \
  > "$CASE_EVIDENCE/a-prompt.json"
```

Allow the agents to finish. The verifier checks one bounded native notice, the actual tool calls and saved results, provider records, and the exact native reply parent. It neither opens the body for B nor acknowledges it.

```bash
pixi run python "$BUNDLE_ROOT/helpers/cccc_lab.py" verify-inbox \
  --run-meta "$RUN_META" --token "$TOKEN" --reply-contains cobalt \
  > "$CASE_EVIDENCE/round-trip.json"

for ROLE in a b; do
  pixi run python "$BUNDLE_ROOT/helpers/cccc_lab.py" transcript \
    --run-meta "$RUN_META" --role "$ROLE" --output "$CASE_EVIDENCE" \
    > "$CASE_EVIDENCE/$ROLE-transcripts.json"
done

pixi run python "$BUNDLE_ROOT/helpers/cccc_lab.py" audit \
  --run-meta "$RUN_META" > "$CASE_EVIDENCE/channel-audit.json"
```

## Accept the Result

Require `round-trip.json` to identify the native notice, the selected chat event, and the authored reply with matching parent. The notice must contain the unread count and guide within 1,024 UTF-8 bytes. The requested marker first becomes visible to B through its explicit read. The tool and provider evidence must show B acknowledged the exact request before sending its reply. The channel audit must pass. Keep the redacted proof and both private transcripts through cleanup.
