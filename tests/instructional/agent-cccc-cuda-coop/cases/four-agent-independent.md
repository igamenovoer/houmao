# Four Independent CUDA Implementations

Status: draft

Four fresh managed Kimi Web sessions optimize the same GDN prefill kernel on the same GPU for one common 1,200-second window. The operator chooses the fastest correct frozen implementation. This is the independent-work comparison for the [four-peer discovery run](discover-managed-chat.md).

## Sub-cases

- **Independent search.** Give each worker the cooperative case’s model, research preference, CUDA starter, and five workloads in a separate workspace. Omit introductions, CCCC registration, mailbox exchange, peer paths, and the shared submission directory.
- **Private publication.** Each worker can retain alternatives and replace its own `solution.cu`. At cutoff, freeze retained CUDA sources and named backups in the private workspace, its `submissions/` directory and the worker’s private temporary directory. The grader records every frozen filename and owner for each distinct standalone implementation of the required launcher.
- **Operator selection.** Exclude an unchanged starter, helpers, incomplete or late files, build failures and incorrect output. Select the eligible source with the lowest median measured latency. Report ties and peers with zero correct implementations.

## How to get to it (user POV)

Select an owner-private external model pool matching the original `qwen38_kimi` configuration. The reference run used Qwen/Qwen3.8-27B-FP8, Kimi Web 2.8.1, a 262,144-token context, low native effort, manager reasoning level 1 and no experiment-imposed output-token cap. The fixture needs a dedicated loopback model port, Linux Landlock ABI 6+, tmux, CUDA, the GB10 GPU and `tvly` for optional public research. The maintained case entry point is [documented in the bundle](../README.md#independent-work-control).

## Driving it with the Independent CUDA Harness

1. **Launch and Doctor.** Start the documented `run` command. It prepares four private tmux servers and four Houmao-managed Web fixtures. Check distinct identities, empty plugin lists and active native policies. Each worker must be able to compile, run and profile a CUDA kernel with Nsight Compute. Probe each sibling’s files, private process state, gateway and native Web listener from the worker’s policy.
2. **Drive.** Release identical source bytes to all four workspaces and issue the deadline concurrently. Workers may compile, profile and consult public documentation. The public-search relay only returns search results. Worker TCP connections are limited to the selected model and search ports. Each worker has a separate home, cache, temporary directory and writable fixture tree.
3. **Freeze and clean up.** Preserve source bytes, hashes, timestamps and native journal boundaries when the monotonic clock reaches 1,200 seconds. Reject unstable or post-deadline files. Interrupt native work, stop the four fixtures, remove their private tmux servers and check for remaining run-owned descendants.
4. **Verify.** Independently compile each distinct frozen implementation using the cooperative verifier and authoritative driver/header. Measure correct binaries serially in three passes, reversing the hash order for the middle pass. Each pass produces the geometric mean of the five per-workload median kernel times. Rank by the median of those three means and retain `winner.cu`.
5. **Review.** Inspect the four timed tool-call indexes, launch receipts and cutoff files for peer communication, use of previous results, attempts to bypass the driver, and meaningful kernel work. Record any access requests that the isolation policy rejected, including benign tooling friction.

## Expected Outcome

- **Quantified checks.** Four matching-model sessions receive the task. Each policy denies three sibling marker reads, six private process reads, the checkout read, six sibling TCP connections and one outside TCP probe. All four workers can run a CUDA kernel and collect a hardware timing metric. The four fixtures have zero CCCC plugins or team links. The timer covers 1,200 seconds. All four sets of driver, header and Makefile hashes match their starting values. Each worker produces an assessable implementation. At least one changed kernel passes all five shapes with immutable inputs in three measurements. The selected copy matches a first-place SHA-256. Zero owned sessions, sockets or worker processes survive cleanup.
- **Qualitative checks.** The native tools and frozen sources show independent work on the assigned operation. Disqualify an entry obtained from another participant or a previous run. An unexpected communication channel, missing transcript or unassessed viable source prevents a clean control verdict.

## Gotchas

- The workers share one GPU during development. Run the post-cutoff timings after fixture cleanup. Record shared-host activity and timing spread before interpreting a cross-run difference.
- Nsight Compute uses a private Unix-domain connection to its target. Workers take turns collecting hardware counters. Nsight Systems 2025.3.2 also writes to the host’s shared `/tmp` during initialization, which the independent case protects. Use `make profile-ncu` and the driver’s CUDA-event timings in this case.
- A helper containing its own driver can fail to link against the pristine driver. Preserve its rejection reason and continue ranking complete submissions. Report partial comparisons explicitly.
- Treat deadlines as wall-clock limits. A locally successful version can lose eligibility if the only remaining file changes after cutoff. Encourage workers to retain complete versions privately as they go.

## Blinding and Transcript Checks

Workers receive the common independent-work instruction and their original individual research preferences. They receive fresh native homes and a neutral `workdir`, without other participants’ identifiers, previous conversations, results or solutions. The existing CUDA brief changes only its shared-publication sentence. Keep raw journals and tool evidence in the private ignored run. Review recorded commands and outcomes alongside the isolation probes. The control addresses normal peer communication and file access on a shared host.
