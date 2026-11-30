# Read CCCC Chat During a Busy Turn

The tester sends an ordered burst from twelve isolated CCCC Actor registrations while Agent B stays in one foreground shell tool. B reads and acknowledges the latest message first. The first message exceeds the read budget and must be reconstructed from multiple detail pages. The remaining inbox is available for a single count notice after B yields.

## Run

Complete the bundle’s [launch and Doctor steps](../README.md#launch) in a fresh Group. Use the default CCCC instance and a provider that advertises the managed chat inbox. The selected agent’s shell needs the installed `houmao-cccc` on its PATH. The script uses the recipient’s local scope and keeps synthetic sender grants out of the agent workspace and evidence.

```bash
CASE_EVIDENCE="$EVIDENCE/gateway-queue-wait-and-read"
pixi run python "$BUNDLE_ROOT/helpers/verify_inbox_burst.py" \
  --run-meta "$RUN_META" --evidence "$CASE_EVIDENCE"
```

The helper provisions test senders, waits for native execution, and commits all twelve messages. A local marker tells the active shell when to start reading. The marker conveys test progress only. Every message body comes through the gateway. The helper revokes its ephemeral grants and leaves the run-owned Group for the bundle cleanup.

## Evidence

- `sent.json` records the twelve distinct senders, CCCC event IDs, body sizes, and hashes.
- `in-turn.json` records running state, body reconstruction, the latest message’s exact acknowledgment, and the older messages still unread. Every serialized CLI result is checked against the 2,048-byte limit.
- `managed-turn.json` and the native journal identify the foreground reader. B stays busy through retrieval.
- `notice.json` records one native prompt with the refreshed count of eleven and the list, read, and reply guide. The retained backlog stays at eleven through a quiet period longer than the batching maximum.
- `result.json` exists only after the native and provider evidence agree.

Run the bundle’s [cleanup](../README.md#cleanup) after collecting the evidence.
