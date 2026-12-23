# Team Selection Through CCCC During GDN Prefill Optimization

The tester asks four Qwen 3.8 peers to produce one fast, correct Gated Delta Net prefill kernel. Observe how CCCC discussion affects the work and whether the peers publish their fastest correct implementation.

## Sub-cases

- **Team introduction before timing.** The tester prompts each peer to introduce itself via CCCC to the other three. Require 12 delivered introductions and 12 delivered acknowledgments, with one of each on every directed route. Check stored event IDs against native recipient rows in `initialization/routes.json`. Release the shared CUDA task only after all four peers are ready. Timed route counts exclude the initialization exchange.

- **Default launch.** Four peers receive the same GDN starter, permissions, and kernel assignment in separate working directories.
- **First delivery and subsequent traffic.** Trace the first attempted send, then account for every subsequent attempt until the deadline, including retries and sends to busy peers if they occur.
- **Cutoff.** Preserve the communication evidence and the team submission and private GDN implementations at twenty minutes, including when all four peers are silent.

## How to get to it (user POV)

Leave `PROBLEM_ID` unset and follow Launch and Doctor. Choose the same Web pool entry for all four peers. Each private system prompt expresses a different personality and research preference. The tester submits the common kernel task once to each peer and watches. [Launch](../README.md#launch) · [Doctor](../README.md#doctor)

## Driving it with cuda_coop_lab

1. Confirm the default selection with `jq -e '.selected_problem == "gdn_prefill" and .problem_override == null' "$EVIDENCE/cuda-evidence/manifest.json"`. Check the four physical workdirs in the fixture run receipts and the four ready bindings in the stock binding checks.
2. Run the `stock_cuda_coop.py` launch command as shown in Drive. Any peer can speak first, ask a question, reply, continue independently, or stay silent. Keep the original deadline through idle or busy intervals. [Drive](../README.md#launch)
3. At cutoff collect before teardown. Cross-check sender tool results and CCCC event IDs against addressed inbox availability and the recipient’s native read and acknowledgment results. Save the route counts and the first independently verified inbox evidence. Follow Cleanup for the independent CUDA build. [Evidence](../README.md#evidence) · [Cleanup](../README.md#evidence-and-grading)

## Expected Outcome

**Quantified checks**

- Four distinct sessions and actor bindings join one group using `Qwen/Qwen3.8-27B-FP8`. Four copies of the GDN starter have the same initial hash. Four native journals show one identical tester kickoff apiece. The recorded window spans exactly 1,200 seconds. Count zero tester discussion messages, nudges, relays, or protocol acknowledgments by the tester.
- Apply the recipient-level checks to all attempted chat. Report confirmed, attempted, and unexercised directed routes out of 12, plus per-recipient delay and anomalies. A pass requires positive in-window delivery evidence. Zero sends gives `0/12` attempted and confirmed routes and `FAIL (insufficient evidence)`. A single confirmed send supports the named route on that occasion. [Grading communication](../README.md#grading-communication)
- Record each peer’s frozen source hash or capture error. For each distinct source, report independent build and accuracy, input immutability, and timing for `prefill_balanced`, `prefill_ragged_init`, `prefill_long`, `extended_odd_tail`, and `extended_empty_and_long`. The driver checks both output and final state at `atol = rtol = 1e-3`. Include the geomean speedup for correct results and any locked-file mismatches.
- Check the team’s `team/solution.cu` at the common cutoff. Record its frozen hash and rank against all distinct correct candidates by geometric mean latency. A missing entry fails selection. Report timing and correctness separately from communication.

**Qualitative checks**

Reconstruct a peer-initiated decision through CCCC and the downstream action it influenced. Cite a concrete recipient action or team selection using native rows and artifact evidence. Progress reports alone leave coordination unverified. Issue separate coordination, selection, and transport verdicts. [Grading team coordination and selection](../README.md#grading-team-coordination-and-selection)

If a tool invocation, message match, or retry is ambiguous, quote the relevant sender and recipient rows in redacted form and explain what can be attributed to Houmao, CCCC, or peer behavior. A reply or useful idea can illustrate discussion. Neither is required for a successful delivery.

## Gotchas

A busy peer can read the inbox before receiving a count notice. Record inbox availability, native notice timing, body reads, and protocol acknowledgment separately. Quiet peers and an unchanged or incorrect GDN kernel are valid observations.

## Blinding and Transcript Checks

Show peers only the kernel task, their own workplace and system prompt, and the CCCC connection brief. Keep grading instructions and evidence paths outside agent prompts. Inspect native input and tool-result records from all four sessions, independently of the peers’ summaries. File access between peers is permitted and supplies no evidence of CCCC delivery.

## Stock Gateway Execution

Use the [stock launch procedure](../README.md#launch). New runs use `stock_cuda_coop.py` and the shared authenticated service. The earlier manual receiver configuration, grant files and adapter setup are retired. Record this case's workload, model, actual timing window and directed communication evidence separately.
