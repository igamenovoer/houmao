# Twenty-Minute Team CUDA Optimization Through CCCC

Status: draft

Can four Houmao-managed Qwen 3.8 peers use CCCC to organize their own work and choose their fastest correct kernel? After an all-peer introduction and acknowledgment exchange, the tester releases one team assignment and observes silently for twenty minutes. Trace both the delivery of the messages and the effect of the discussion on implementation, measurement, or selection.

## Case Index

| Case | Workload | Decision |
| --- | --- | --- |
| [Discover managed team chat](cases/discover-managed-chat.md) | Set `DISCOVERY=1`, use either workload | Can peers discover Actor addressing and recover from mistakes through the manager? |
| [Four independent implementations](cases/four-agent-independent.md) | GDN prefill, four isolated workers, 20 minutes | Which correct kernel does the operator select when participants work without peer communication? |
| [GDN prefill](cases/four-agent-cuda-coop.md) | Manifest default, five verification shapes | Did peer discussion influence the work, and did the team choose its fastest verified kernel? |
| [Fused MoE](cases/manifest-problem-switch.md) | Explicit `--problem fused_moe`, four verification shapes | Can a fresh team coordinate and choose its fastest correct MoE implementation? |

Start each cooperative case with a fresh group and four fresh sessions. Each cooperative run samples up to 12 directed routes. The independent case runs four fresh sessions without a group. Record each run separately and limit conclusions to the workload and twenty-minute window.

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

## Baseline and Isolation

Use the Houmao checkout, Pixi, Bash, `jq`, `curl`, tmux, `make`, a CUDA compiler, and a GPU visible to `nvidia-smi`. Run one case at a time on that GPU. `ncu` and `nsys` are available to peers when installed. The independent verifier uses `nvcc`.

When `tvly` is on the tester’s PATH, the shared kickoff gives all four peers its executable path and a Tavily web search example. Each peer decides whether to search.

Select one external Kimi Web model-pool entry for `Qwen/Qwen3.8-27B-FP8` with `HOUMAO_TEST_MODEL`. Omit `max_output_tokens` from the pool entry. The twenty-minute deadline is the experiment’s only budget. The model still has its native context window. The current DSH fixture requires an explicit output-token limit, so use Kimi Web for this case. All four launches use the same client, routing, reasoning settings, and tools. Set `CCCC_ENDPOINT` to a running receiver-v2 CCCC service with timed push delivery. Require the managed chat inbox capability. The tester samples unread counts and listed event IDs throughout the timed run. Use matching workspace builds of `houmao-mgr` and `houmao-cccc`. Keep credentials outside the checkout. [Fixture guide](../../../scripts/agents/test-fixtures/README.md) · [Plugin setup](../../../packages/houmao-cccc/README.md)

Each peer has its own physical `workdir`, CUDA sources and build products. In the discovery variant, the harness writes the workload brief, starter kernel, driver, header and Makefile only at timed release. “Private” is a working convention. The four sessions run as the same OS user and can access each other’s files. CCCC chat is the team discussion channel. Every workspace has a link to the same initially empty team directory. Peers decide how to research, implement, and measure, who speaks, and when. The shared task asks them to keep their best verified kernel in `team/solution.cu` and use the full remaining time to pursue faster correct variants. CCCC may display its first actor as `foreman` in membership metadata. All four receive the same assignment and authority in this experiment.

## Launch

From the checkout root, use one Bash shell for the case. Leave `PROBLEM_ID` unset for GDN. Set `PROBLEM_ID=fused_moe` for MoE. A run-private link under `tmp/instructional-tests/` points to the neutral runtime path. Prepare the four fixture workspaces, then configure the fresh Group and launch each gateway with its selected Actor registration.

```bash
set -euo pipefail
umask 077
unset TMUX TMUX_PANE TMUX_TMPDIR
: "${CCCC_ENDPOINT:?Set the CCCC receiver endpoint}"
: "${HOUMAO_TEST_MODEL:?Select the external Qwen Web pool key}"
unset HOUMAO_TEST_MODEL_PEER_A HOUMAO_TEST_MODEL_PEER_B HOUMAO_TEST_MODEL_PEER_C HOUMAO_TEST_MODEL_PEER_D
REPO_ROOT=$(git rev-parse --show-toplevel)
cd "$REPO_ROOT"
BUNDLE_ROOT="$REPO_ROOT/tests/instructional/agent-cccc-cuda-coop"
FIXTURE="$REPO_ROOT/scripts/agents/test-fixtures/fixture.py"
LAB="$BUNDLE_ROOT/helpers/cuda_coop_lab.py"
case "${PROBLEM_ID:-gdn_prefill}" in
  gdn_prefill) CASE=four-agent-cuda-coop; problem_args=() ;;
  fused_moe) CASE=manifest-problem-switch; problem_args=(--problem fused_moe) ;;
  *) exit 2 ;;
esac
export HOUMAO_MGR="${HOUMAO_MGR:-$REPO_ROOT/.pixi/envs/default/bin/houmao-mgr}"
export HOUMAO_CCCC="${HOUMAO_CCCC:-$REPO_ROOT/.pixi/envs/default/bin/houmao-cccc}"
CCCC_PRIVATE_ROOT="${CCCC_PRIVATE_ROOT:-$HOME/.local/state/houmao/cccc-instructional}"
service_args=()
if [[ -n "${CCCC_SERVICE_RUNTIME:-}" || -n "${CCCC_PROVIDER_BINARY:-}" ]]; then
  service_args=(--service-runtime "${CCCC_SERVICE_RUNTIME:?Set the local runtime receipt}"
                --provider-binary "${CCCC_PROVIDER_BINARY:?Set the matching binary}")
fi
variant_args=()
skill_args=()
common_prompt=common
if [[ "${DISCOVERY:-0}" == 1 ]]; then
  variant_args=(--discovery)
  skill_args=(--no-system-skills)
  common_prompt=discovery
fi
pixi install
test -x "$HOUMAO_MGR"
test -x "$HOUMAO_CCCC"
curl -fsS "$CCCC_ENDPOINT/api/v1/health" >/dev/null
mkdir -p "$REPO_ROOT/tmp/cuda-coop" "$REPO_ROOT/tmp/instructional-tests"
RUN_TMP=$(mktemp -d "$REPO_ROOT/tmp/cuda-coop/$(date -u +%Y%m%dT%H%M%SZ)-XXXXXXXX")
RUN_ID=${RUN_TMP##*/}
RUN_LINK="$REPO_ROOT/tmp/instructional-tests/$RUN_ID"
git check-ignore -q "$RUN_TMP"
git check-ignore -q "$RUN_LINK"
ln -sT "$RUN_TMP" "$RUN_LINK"
EVIDENCE="$RUN_TMP/evidence/agent-cccc-cuda-coop/$CASE"
RUN_META="$RUN_TMP/run-meta.json"
mkdir -p "$EVIDENCE" "$RUN_TMP/runtime" "$RUN_TMP/scripts"
peers=(peer-a peer-b peer-c peer-d)
cleanup() {
  if [[ -s "$RUN_META" ]]; then
    pixi run python "$LAB" stop --keep-group --run-meta "$RUN_META" > "$EVIDENCE/stop.json"
  else
    for peer in "${peers[@]}"; do
      if [[ -s "$EVIDENCE/$peer-prepare.json" ]]; then
        dir=$(jq -er '.run_dir' "$EVIDENCE/$peer-prepare.json")
        pixi run python "$FIXTURE" stop --run-dir "$dir" > "$EVIDENCE/$peer-stop.json" || continue
      fi
    done
  fi
}
trap cleanup EXIT
pixi run python "$LAB" show-manifest "${problem_args[@]}" > "$EVIDENCE/manifest-resolved.json"
model=$(jq -er '.team_model' "$EVIDENCE/manifest-resolved.json")
pixi run python "$FIXTURE" check --pool-key "$HOUMAO_TEST_MODEL" --mode web --surface manager --live > "$EVIDENCE/pool-check.json"
jq -e --arg model "$model" '
  .configuration.model == $model and
  (.configuration.model_options | type == "object" and .max_output_tokens == null)
' "$EVIDENCE/pool-check.json" >/dev/null
for peer in "${peers[@]}"; do
  prompt="$RUN_TMP/runtime/$peer.md"
  cat "$BUNDLE_ROOT/helpers/prompts/$common_prompt.md" "$BUNDLE_ROOT/helpers/prompts/$peer.md" > "$prompt"
  pixi run python "$FIXTURE" prepare --pool-slot "$peer" --mode web --surface manager \
    "${skill_args[@]}" --prompt-mode unattended --tmux-server new --role "$peer" --system-prompt-file "$prompt" \
    --run-root "$RUN_TMP/runtime/$peer" > "$EVIDENCE/$peer-prepare.json"
done
pixi run python "$LAB" configure "${problem_args[@]}" "${variant_args[@]}" --endpoint "$CCCC_ENDPOINT" \
  --private-root "$CCCC_PRIVATE_ROOT" "${service_args[@]}" \
  --run-meta "$RUN_META" --evidence-root "$EVIDENCE" > "$EVIDENCE/configure.json"
```

To collect native status and vendor progress, add `--progress-endpoint http://127.0.0.1:PORT`, `--progress-config "$CCCC_PRIVATE_ROOT/adapter.json"`, and `--progress-daemon-socket /absolute/path/to/daemon.sock` to `configure`. Use a fresh config path under the owner-private root and the isolated CCCC daemon's socket. After configuration, start `pixi run python -m houmao_cccc.progress_adapter --config "$CCCC_PRIVATE_ROOT/adapter.json" --port PORT` with the chosen loopback port. The adapter file contains the four private registration tokens.

Pass `--verify-trace-after-relaunch` to `configure` to verify a retained signature after communication collection. Once the clock ends and collection finishes, the helper interrupts the selected detached gateway and relaunches its verified generation, checks the original native body and CCCC binding, and inspects one Send with signed managed-self authority.

## Doctor

```bash
pixi run python "$LAB" doctor --run-meta "$RUN_META" > "$EVIDENCE/doctor.json" 2> "$EVIDENCE/doctor.stderr"
pixi run python "$LAB" delivery --run-meta "$RUN_META" --policy batch --quiet-interval 6 --max-wait 15 > "$EVIDENCE/delivery.json"
```

Require four distinct managed sessions, actor identities, bindings, and workdirs in one fresh group. Doctor checks the group roster at every gateway, model selection, readiness, native body identity since launch, GPU, and seeded files. Confirm that the batch policy became active on all four bindings. The six- and fifteen-second settings govern batching. They impose no speaking schedule or end-to-end latency requirement.

## Drive

```bash
window_exit=0
pixi run python "$LAB" run-window --run-meta "$RUN_META" > "$EVIDENCE/window.json" 2> "$EVIDENCE/window.stderr" || window_exit=$?
collection_exit=125
if [[ -s "$EVIDENCE/window/cutoff.json" ]]; then
  collection_exit=0
  pixi run python "$LAB" collect --run-meta "$RUN_META" > "$EVIDENCE/collect.json" 2> "$EVIDENCE/collect.stderr" || collection_exit=$?
fi
```

During initialization, each peer requests a conversational acknowledgment from each teammate. The tester verifies the original chat events and linked replies before starting the 1,200-second clock. `initialization/routes.json` records route coverage and native event IDs. A discovery trial also records the inspected inputs and observed command outcomes. [Discovery case](cases/discover-managed-chat.md)

When all four peers are ready with empty inboxes, the helper records history, journal offsets, and source hashes. It then sends the same kernel assignment and absolute deadline to all four concurrently. Measure kickoff skew against the four native journals. The tester observes gateway health, bindings, inboxes, and sender progress for recent in-window sends using read-only calls for the full twenty minutes. All follow-up messages and acknowledgments come from the peers.

At 1,200 seconds the helper first freezes the shared submission, then records journal end offsets and freezes the available source files, then requests an interrupt on each run-owned session. It records capture times and rejects source files that changed after the deadline. `collect` copies the bounded native journal excerpts and reads each actor’s paginated history and each sender’s delivery receipts before teardown. Filter by the release and cutoff timestamps. A receipt retrieved later may describe later work. Record an uncertain boundary when native append times or pre-cutoff journal offsets cannot establish which side of the deadline a record belongs to. The CCCC event gives the original send timestamp. Native rows timestamp count notices and complete detail or acknowledgment results. For a post-cutoff binding check, keep the observation time and the interrupt time distinct.

## Evidence

Store raw evidence in `$EVIDENCE`, accessible through the operator link. Keep it owner-private. Operator views may contain scoped handles and native tool arguments. Cite redacted identifiers or file and row references in the report.

| Question | Evidence |
| --- | --- |
| Did the introductory messages reach every peer? | `initialization/prompts.json`, `dispatch.json`, and `routes.json` identify the prompts, directed routes, stored events, native journal rows, and peer readiness before task release. |
| Did four peers get a fair start? | `manifest-resolved.json`, `pool-check.json`, four prepare receipts and their launch identities, `configure.json`, `doctor.json`, `delivery.json`, `window/baseline.json`, `window/history-before.json`, `window/release.json`, `window/kickoffs.json`, and the four native kickoff rows |
| What did the tester observe? | `window/*-observations.jsonl` records host timestamps, status, binding identity, read-only inbox snapshots, and the latest sampled sender progress. Each sample also records journal byte offsets, which can confirm that a row existed before cutoff. Compare each actor’s final read-only `window/communication/<peer>/binding-after.json` to its initial binding before teardown. Inspect any gaps, disconnects, and changes in binding or session identity. |
| What happened to each attempted send? | Sender tool call and result, `window/communication/<peer>/history.json`, `deliveries-*.json` in the sender’s evidence, the recipient’s `inbox-activity.json`, and its native journal excerpt under `window/communication/<peer>/runtime/homes/`. `window/collection.json` lists capture errors. |
| Did a signed trace survive gateway relaunch? | With `--verify-trace-after-relaunch`, `window/trace-after-relaunch.json` records the selected event, signature verification outcome and signer fingerprint, or the step that blocked verification. The report omits signature bytes and credentials. |
| What was available at the deadline? | `window/timer.json`, `window/cutoff.json`, `window/cutoff/<peer>/`, and `window/interrupts.json`. Capture times bound any uncertainty at the deadline. |
| Which CUDA implementations worked? | `window/cuda-results.json` records the submitted source hash, its rank, matching private sources, fastest correct hashes, and any incomplete comparisons. Under `window/cuda/<sha256>/`, `independent-verify.json` records the clean build and driver result, including workload timings. `solution-diff.patch` shows the change from the starter. |

### Grading Team Coordination and Selection

Trace a concrete decision during the timed task. Cite the CCCC event, the recipient’s explicit native detail result, and a subsequent action that depended on it. Examples include volunteering for an investigation another peer then leaves to them, testing a teammate’s variant, applying a suggested change, or using another peer’s timing to decide which code to ship. Tie the action to a command, source, timing result, or published hash. Introductions, acknowledgments, parallel progress reports, and an unanswered proposal establish no such dependency. Report coordination as `PASS` when the trace supports it, otherwise `FAIL (insufficient evidence)`. No speaking quota, assigned role, or handoff sequence applies.

The source frozen at `window/cutoff/team/solution.cu` is the team's entry. Build it and each distinct frozen private implementation against the authoritative driver after stopping all peers. Rank correct candidates by the geometric mean of their per-workload median kernel times (`custom_ms`, lower wins). Record the chosen hash, matching peers, rank among distinct correct hashes, per-shape timings, and any incomplete comparison. Mark selection `PASS` when the team submitted a correct first-ranked or tied-first kernel and all frozen alternatives could be assessed. An absent or late submission fails selection even if a private candidate won. With only one distinct correct implementation, describe how little its rank establishes. Treat small timing differences as measured on this run. The team objective requires both coordination and selection to pass. Give delivery its own verdict below.

### Grading Communication

Exclude the events in `window/history-before.json` and the native rows before the baseline offsets from the timed verdict. Start with actual send and reply attempts in the four timed sender journals, including errors before an event was stored. Merge copies of a stored event by `event_id`. For each intended recipient, record the sender, operation or event ID, destination, send time, receipt attempts and states, native journal location, and observed delivery time. Resolve recipients from the actual send/reply addressing and group membership. Visibility in a history query alone cannot establish delivery.

Keep four facts per recipient: availability in the addressed inbox, count-notice handoff, body retrieval, and acknowledgment. Use ID, intended recipient, mode, text, and native timing to reconcile body retrieval. An inbox snapshot reports that its listed IDs were readable by that peer. The sender’s receipt identifies availability, expiration, and independent notice outcomes. Label later receipt observations with their timestamps. Count notices cover an arrival watermark and carry only the unread count and guide. An explicit `chat get-body` result supplies body retrieval evidence. A successful `chat mark-read` result supplies read-marker evidence. Verify reply ancestry separately. History visibility, repeated retrieval, and notice retries have their own observations. Inspect adjacent native journal rows when a tool result was wrapped or paged.

Report attempted and available directed routes out of 12. For a communication `PASS`, require positive in-window evidence of addressed inbox availability, evidence for all valid in-scope attempts, correct recipient scope and body integrity where observed, and zero evidenced channel outages. Count unopened or unacknowledged messages separately from missing deliveries. A valid rejection, misroute, corruption, retention loss within the window, or channel outage warrants `FAIL` with its evidence. Use `FAIL (insufficient evidence)` for zero traffic or unresolved evidence. Record malformed peer commands as usability findings. Record coordination and kernel selection independently.

## Cleanup

Collect communication evidence and retain the group for inspection in CCCC. Stop only this run’s four sessions and private sockets. Verify each distinct frozen source once on the idle GPU against the authoritative driver and header. If an agent survives cleanup, resolve its recorded run-owned process before timing kernels.

```bash
trap - EXIT
cleanup_exit=0
cleanup || cleanup_exit=$?
cuda_exit=0
if (( cleanup_exit == 0 )) && [[ -s "$EVIDENCE/window/cutoff.json" ]]; then
  pixi run python "$LAB" verify-cuda --run-meta "$RUN_META" --verify-dir "$RUN_TMP/runtime/verify" \
  > "$EVIDENCE/verify.json" 2> "$EVIDENCE/verify.stderr" || cuda_exit=$?
else
  cuda_exit=125
fi
jq -n --argjson w "$window_exit" --argjson c "$collection_exit" --argjson s "$cleanup_exit" --argjson v "$cuda_exit" '{window:$w,collection:$c,cleanup:$s,cuda:$v}' > "$EVIDENCE/exit-codes.json"
find "$EVIDENCE" -type f ! -name evidence-check.txt | sort > "$EVIDENCE/evidence-check.txt"
```

Inspect `stop.json` for all four stop receipts, run-owned tmux cleanup, grant revocations, group retention, and credential removal. Record any residue and its exact owner. Keep the evidence, run metadata, and all cited artifacts. Runtime builds can be discarded after verification. On an interrupted or partial launch, the exit trap uses the metadata or the individual fixture receipts to clean up. Preserve the failed step’s diagnostics and assign `BLOCKED` if setup prevented a valid drive. Use `VERIFIED-UNREACHABLE` for a demonstrated unavailable external prerequisite.

### Run Report

After cleanup, write a redacted Markdown report to the operator’s explicit destination, otherwise under `IMSIGHT_SKILL_OUTPUT_DIR` if set (relative paths resolve from the checkout root). The default is `$REPO_ROOT/.imsight-arts/project-mgr/agent-driven-testing/reports/$RUN_ID.md`. Include checkout and tool versions, model and pool key, group and window, attempted sends, recipient-level outcomes, route coverage, timing uncertainty, and separate verdicts for coordination, kernel selection, and message delivery. Include the retained group URL. Cite one concrete end-to-end trace or the first failed checkpoint. Record CUDA results, interference, cleanup, and usability issues separately. Both cases remain draft until a live report supports promotion.

## Helpers

`pixi run python "$LAB" --help` lists the manifest, setup, observation, verification, and teardown commands invoked above. The guided system prompt supplies CCCC usage. The discovery prompt supplies the manager entrypoint. The four private additions describe research preferences. The CUDA fixtures and problem selection live alongside the harness. [Prompts](helpers/prompts/) · [CUDA fixtures](helpers/problems/) · [Manifest](manifest.toml)
