# Managed CCCC Qualification

Use these checks to qualify the selected stock CCCC binary and installed Houmao plugin. Each run provisions an isolated daemon, a private shared CCCC gateway and two passive Actors. The maintained agent fixture launches two real managed agents with separate identities and private tmux servers. Each agent connects through its own plugin.

## Prepare

Install the optional wheel or its development environment, the supported Kimi Code executable, and an unmodified CCCC binary. Use an explicit model supported by the selected fixture case. Place the model environment outside the checkout in a private file. The commands below use the Cloud API fixture. They require operator-provided values for `BINARY`, `MODEL` and `MODEL_ENV`.

```bash
umask 077
unset TMUX TMUX_PANE
mkdir -p "$PWD/tmp/cccc-real"
run=$(mktemp -d "$PWD/tmp/cccc-real/lab-XXXXXXXX")
inputs=(--binary "$BINARY" --case cloud-api --client kimi --model "$MODEL" --env-file "$MODEL_ENV")
```

## Launch

```bash
pixi run python scripts/qualification/cccc/real_agents.py "${inputs[@]}" --run-root "$run/exchange"
pixi run python tests/instructional/agent-cccc/helpers/verify_inbox_burst.py "${inputs[@]}" --run-root "$run/burst"
```

The first run checks [agent-authored chat and deferred Mail](cases/two-agent-chat-round-trip.md). The second checks [foreground reads](cases/gateway-queue-wait-and-read.md), [idle dispatch](cases/busy-push-waits-for-idle.md) and [offline arrivals](cases/gateway-reconnect-pending-delivery.md). See the [batch case](cases/push-batch-replies-by-handle.md) for additional manual checks. The [multi-peer case](../agent-cccc-cuda-coop/README.md) uses a separate run root.

## Evidence and Cleanup

Use only a new run directory for each invocation. Keep private configuration, keys, journals and raw tool output inside the selected private root. Each runner stops only its owned launch identities, service and stock daemon, including on failure. Check `cleanup.json` for every captured agent. After review, retain sanitized counts, native IDs and outcomes from `qualification.json`. Remove the disposable roots and the matching short socket directory under `tmp/cccc-stock`. Never publish credentials or transcripts. A failed or absent prerequisite leaves that run unqualified.
