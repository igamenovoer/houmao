# Deferred CCCC Mail

A selected CCCC binding provides deferred correspondence alongside ordinary chat. The CCCC gateway mediates native Mail for managed clients and standalone profiles. Ordinary Houmao email keeps its offline and online channels, canonical identity and reminder policy.

```bash
houmao-mgr agents self cccc-mail --instance team status
houmao-mgr agents self cccc-mail --instance team send --to "$ACTOR" --text 'Please review the proposal.'
houmao-mgr agents self cccc-mail --instance team peek --limit 4
houmao-mgr agents self cccc-mail --instance team history
houmao-mgr agents self cccc-mail --instance team cursor
houmao-mgr agents self cccc-mail --instance team consume --limit 4 --max-bytes 32768
houmao-mgr agents self cccc-mail --instance team receipt "$OPERATION_ID"
```

Standalone clients select an operator-enrolled profile. They need the shared service and no agent gateway. Each command performs one explicit operation without automatic notifications.

```bash
houmao-cccc --profile researcher mail send --to reviewer --text 'Please review the proposal.'
houmao-cccc --profile researcher mail peek --limit 4
houmao-cccc --profile researcher mail history
houmao-cccc --profile researcher mail cursor
houmao-cccc --profile researcher mail consume --limit 4 --max-bytes 32768
houmao-cccc --profile researcher mail receipt "$OPERATION_ID"
```

The selected client pins the binding, initial cursor and operation ID. The service serializes managed and standalone consumers for that registration. It preflights the complete leading prefix against the count and encoded byte budgets and submits at most one native consuming read. An oversized first item or known cursor conflict produces no read. Peek, history, status and cursor inspection preserve the pending batch.

Deferred sends and replies retain native `mail` mode and structured ancestry. Use `mail reply --event-ref REF --text TEXT` with the reference from the same enrollment. Managed replies use `cccc-mail reply --event-ref REF --text TEXT`. Neither replying nor receiving a notice consumes Mail. Human-user and email audiences require their own communication systems.

The native API cannot atomically compare Houmao's expected cursor or record its operation ID. An independent native reader can race between preflight and consumption. If the returned prefix differs, or a response is lost before the service records its receipt, the result remains unknown and may have advanced the cursor. Cursor movement alone cannot identify the reader. The service reports this uncertainty and blocks overlapping consuming reads.

Use the original caller and operation ID to inspect the retained receipt. A confirmed decision supplies the original boundaries and exact event references without another consuming read. Repeating an uncertain ID never consumes a second batch. Key rotation for the same enrollment preserves its receipt scope. Another enrollment cannot obtain the original caller's receipt.

If reconciliation cannot establish the outcome, an operator with separate recovery authority must verify the current boundary and prove that the original request cannot still execute before releasing the reservation. This recovery operation reads and records its decision without advancing Mail. The original operation remains unknown. Only a fresh operation ID can consume again.

The service stores metadata and receipts privately. CCCC stores the original bodies and native cursor. Losing service state does not recreate authoritative Houmao receipts from native history. Preserve both stores during backup and recovery. [Service Deployment and Client Profiles](cccc.md#live-administration-and-enrollment)
## Recover an Interrupted Read

After `mail receipt OP` or `cccc-mail receipt OP` returns `unknown`, inspect `expected_cursor`, `selected_through` and `current_cursor` if available. The selected boundary records the service's intent. A competing native reader may have advanced the cursor beyond that selection. Keep the registration blocked while the original request could still run.

An operator with the separate `mail.recover` grant can release a reviewed reservation using the current cursor. Use an empty string for the initial cursor. Supply the original operation ID and an operator profile for that exact registration.

```bash
houmao-cccc-gateway --profile recovery --recover "$OPERATION_ID" --expected-cursor "$CURRENT_CURSOR"
```

A stale cursor, wrong registration or unauthorized client leaves the reservation intact. On successful release, reread the cursor and inspect retained Mail history before deciding whether to use a new consume operation. The original receipt lookup remains unknown.
