# Timed CUDA Cooperation Through Stock CCCC

Four independently fixture-launched Houmao agents share one authenticated CCCC gateway backed by an unmodified local daemon. Each uses the manager's chat and Mail commands. The helper preserves the workload manifest, neutral per-peer CUDA workspaces, shared team submission, timed cutoff and independent verifier. Select the same explicit model and settings for cooperative and independent comparisons.

## Launch

Use the repository Pixi environment and an independently built stock binary. A local NVIDIA GPU, `nvcc`, `make`, an explicit model and an external private model environment are required. Keep the run directory inside ignored `tmp/`. The helper owns and stops its private agent sessions, gateway and daemon, using isolated tmux servers through the fixture.

```bash
umask 077
unset TMUX TMUX_PANE TMUX_TMPDIR
pixi run python tests/instructional/agent-cccc-cuda-coop/helpers/stock_cuda_coop.py \
  --binary "$PWD/tmp/cccc-stock/target/debug/cccc" \
  --env-file /absolute/private/model.env --client kimi --model MODEL_KEY \
  --run-root "$PWD/tmp/cuda-coop/fresh-run" --problem gdn_prefill --timeout 1300
```

For communication qualification without kernel compilation or timing, add `--communication-only --duration 210 --timeout 315`. This sends four synthetic greetings to all 12 directed routes, asks peers to retrieve and silently ACK them, and records shared service and native journal evidence in `communication.json`. The helper does not claim a kernel result from that smoke.

The manifest defaults to a 1,200-second experiment. `--problem fused_moe` selects the other complete workload and its own expected shapes. `--duration` permits an explicitly labeled short smoke. A shorter run does not qualify the twenty-minute experiment. `--timeout` bounds each fixture prompt and should exceed the selected window. No receiver endpoint, native credential or shared socket is exposed to an agent. The service and passive Actor provisioning belong to the maintained `real_agents.py` fixture runner.

The current host has a GB10 GPU. GPU availability alone supplies no CUDA workload or speedup acceptance. Record the actual model, source revision, binary digest, run window, cleanup and verifier results. Avoid running simultaneous kernel timing experiments on that GPU.

## Evidence and Grading

Review `cuda-evidence/manifest.json`, `release.json`, `cutoff.json`, `prompt-results.json`, per-peer history and `verification/*/independent-verify.json`. At cutoff the helper copies each peer's `solution.cu` and shared `team/solution.cu`. It stops the agents before compiling each frozen submission with the untouched driver and API header. Every expected shape and input-immutability check must pass. Assess the measured geometric mean, minimum and stretch targets from the selected manifest. A missing team submission fails selection.

Assess communication independently from kernel correctness and speed. Native history establishes storage and reply ancestry. The fixture's managed journals and service receipts establish count notices, explicit retrieval, exact recipient ACKs and any processing reports. A count notice alone supplies no body retrieval evidence. Inspect all attempted routes out of 12, mark incomplete evidence explicitly and report command mistakes as usability findings. Shared chat may be working even when no submitted kernel passes, and a fast kernel alone establishes no successful collaboration.

Retain the original case descriptions and problem assets for workload interpretation. The former patched configuration and cleanup paths have been removed from `cuda_coop_lab.py`. Use `stock_cuda_coop.py` for new cooperative runs. Historical patched runs remain historical evidence.

## Independent Work Control

Use this entry point for the [four-agent independent case](cases/four-agent-independent.md). It runs the complete launch, Doctor, timed drive, cutoff, cleanup and independent grading flow. Supply an external model pool and a fresh Git-ignored output path. Use the same model selection as the cooperative comparison.

```bash
umask 077
unset TMUX TMUX_PANE TMUX_TMPDIR
: "${HOUMAO_TEST_MODEL_POOL:?Select the private external pool containing qwen38_kimi}"
RUN_ROOT="$PWD/tmp/cuda-independent/$(date -u +%Y%m%dT%H%M%SZ)-${RANDOM}"
pixi run --locked python tests/instructional/agent-cccc-cuda-coop/helpers/cuda_independent.py run \
  --model-pool "$HOUMAO_TEST_MODEL_POOL" --pool-key qwen38_kimi --run-root "$RUN_ROOT"
```

The helper uses the same manifest and independent CUDA verifier as the cooperative case. It runs the selected stock native executable under a per-worker Linux Landlock policy. GPU access, installed system tools, the model service and stateless public search remain available. The operator reviews `$RUN_ROOT/evidence/agent-cccc-cuda-coop/four-agent-independent/`, including `doctor.json`, `kickoffs.json`, `timer.json`, `cutoff.json`, per-peer tool indexes, `stop.json`, `ranking.json`, and `winner.cu`. The usual skill report destination applies. Regrade an already stopped, frozen run with `cuda_independent.py rank --run-root "$RUN_ROOT"` through Pixi.


## Recorded Stock Smoke

The [2026-12-23 communication report](reports/2026-12-23-stock-communication-smoke.md) records a bounded four-agent run, explicit reads and ACKs, and one bounded count notice. It identifies the prompt-result and presentation-evidence gaps and makes no kernel performance claim.
