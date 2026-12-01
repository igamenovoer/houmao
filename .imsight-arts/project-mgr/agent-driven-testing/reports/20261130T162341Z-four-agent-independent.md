# Four Independent CUDA Agents on GDN Prefill

**PASS. Peer B produced the fastest correct kernel, at 0.4633 ms and 61.70× the reference speed.** Four isolated agents received the same 20-minute assignment. The operator graded 19 distinct sources after cutoff. Thirteen passed all five workloads on all three runs. B’s private `solution.cu` and its archived `v3_stage_vab.cu` matched the selected file byte for byte. [Winning CUDA source][winner] · [Full ranking][ranking]

The cooperative team’s earlier submission measured **0.3783 ms** against the independent winner’s **0.4642 ms** in a separate, interleaved rebenchmark. That gives the cooperative submission **18.5% lower latency** for this pair of runs. [Matched comparison][comparison]

## What Each Worker Found

| Worker | Distinct sources graded | Correct | Fastest retained version | Best latency | Reference speedup |
| --- | ---: | ---: | --- | ---: | ---: |
| B | 3 | 3 | [v3, asynchronous prefetch][b] | **0.4633 ms** | **61.70×** |
| D | 6 | 3 | [Archived v2][d] | 0.4708 ms | 60.51× |
| C | 7 | 4 | [Archived v2, key/query prefetch][c] | 0.4889 ms | 59.10× |
| A | 3 | 3 | [v3, eight-way unrolling][a] | 0.6125 ms | 47.12× |

A and B independently kept one full state row in each thread’s registers. B used asynchronous copies to stage upcoming key, query, value and gate inputs in three shared-memory buffers. C split each row between two threads. D’s best version split it across four. The six rejected sources were C’s and D’s scratch test programs, which could not link as standalone kernels against the pristine driver. [A’s source][a] · [B’s source][b] · [C’s source][c] · [D’s source][d] · [Grading evidence][ranking]

Keeping earlier versions mattered. D’s archived v2 took **0.4708 ms**, while its final `solution.cu` took **0.5807 ms**. C’s archive also edged its final file, by 0.0003 ms. B finished with 11 minutes 46 seconds available, A with 10 minutes 6 seconds and C with 2 minutes 24 seconds. D’s last tool call came 2.6 seconds before cutoff. Each agent received one assignment. [Per-worker results][scores] · [Native completion times][second]

## Comparison With the Cooperative Team

A later profile rebuilt all 17 correct frozen kernels on the same GB10. The cooperative submission won all 24 original finalist rounds. Independent D’s archived v2 won all eight rounds for one held-out ragged batch. [Matched GPU profile and hardware counters](20261201T061316Z-equal-ground-gdn-profile.md) · [Interactive case comparison](../../../../tmp/cccc-chat-report/g_594d38fe0997.html#comparison)

The operator rebuilt three frozen files against the same driver and CUDA flags, then ran them serially in three rotating orders on the same GB10. Each file occupied each position once. All three passed every workload. [Measurement order and results][comparison]

| Frozen source | Median latency | Range across three runs |
| --- | ---: | ---: |
| Independent winner, B’s v3 | 0.4642 ms | 0.4622–0.4675 ms |
| Cooperative team submission, A’s v4 | 0.3783 ms | 0.3746–0.3797 ms |
| Fastest private file from the cooperative run, A’s v6 | 0.3753 ms | 0.3748–0.3799 ms |

The earlier chat shows where cooperation helped. C applied B’s tuning suggestion to D’s code, and several peers checked shared submissions. A developed the cooperative team’s eventual v4 before its first recorded timed inbox check. These observations support a contribution from shared experiments and review. One run per condition, different stopping times and different selection rules leave the size of the performance gain attributable to chat undetermined. [Cooperative run and conversation evidence][cooperative]

## Run Conditions and Checks

The scored window ran from **16:23:41 to 16:43:41 UTC on 30 November 2026**, with 1,200.0002 elapsed seconds at freeze. The standalone checkout was on `devel` at `25d976a0` with local changes. The draft case definitions stayed fixed throughout the scored run. Four fresh Houmao 3.2.1 managed Kimi Web 2.8.1 sessions used `Qwen/Qwen3.8-27B-FP8`, pool entry `qwen38_kimi`, 262,144-token contexts and reasoning level 1 (low). Each received its original research preference and the same GDN starter. The machine used CUDA 13.0.88 and an NVIDIA GB10 (`sm_121`). [Case and instructions][case] · [Checkout and run identity][meta] · [Model settings][pool] · [GPU and compiler][gpu] · [Clock][clock]

| Check | Verdict | Observation |
| --- | --- | --- |
| Independent work | PASS | All four received the assignment. Each fixture had a private workspace, native session and gateway, with zero CCCC plugins. All 24 connections to another worker’s gateway or native web listener were denied. The four policies also denied 40 file or process-state reads and four outside TCP probes. [Preflight][doctor] · [Admission receipts][kickoffs] |
| Private source capture | PASS | The operator rehashed all 50 frozen files. All 12 original driver, header and Makefile hashes matched. A separate scan of hidden work directories and text backups found no additional retained implementation. [Cutoff inventory][cutoff] · [Source check][extra] · [Verification][second] |
| Operator selection | PASS | The grader ranked 13 correct kernels by the median of three runs. Each run used the geometric mean of the five workloads’ median CUDA-event times. It checked accuracy and input immutability on every workload. B’s three scores were 0.46323, 0.46330 and 0.46587 ms. [Grader results][ranking] · [Winner by workload][scores] |

The four native journals recorded 59, 36, 83 and 68 tool calls from A through D. The calls show work on local source, CUDA measurements and private debugging files. The review found zero peer messages, file transfers, accesses to earlier results or public-search calls. B and D checked their own empty Git histories. C inspected its own untracked files. A, C and D tried the host’s shared temporary directory for hardware probes, received permission errors and continued in private scratch space. [Tool and error audit][audit] · [A’s actions][aa] · [B’s actions][ab] · [C’s actions][ac] · [D’s actions][ad]

## Setup, Timing Uncertainty and Cleanup

The shared temporary path accounted for the scored scenario’s `usability-issue`. The two discarded starts were `harness-gap` findings. [Native errors][audit] · [Retired-run evidence][retired]

Two discarded starts preceded the scored run. The first stopped during input setup before the agents received an assignment. During the second, the isolation policy blocked Nsight Compute’s default TCP connection to its own target. The operator retired that run before scoring and switched the profiler to a private Unix-domain connection. Each of the four fresh workers then collected a real GPU timing metric before release. Nsight Systems 2025.3.2 requires shared `/tmp` on this host. The control used Nsight Compute and CUDA-event timings. [First cleanup][first] · [Profiler diagnosis][retired] · [Retired-run cleanup][retired-stop] · [Scored preflight][doctor]

The workers shared the GPU during development. Grading began after all four stopped. Periodic device samples saw the verifier and one unidentified process entry during the post-cutoff period. The timing ranges above show the variation across measurements. All four managed bodies stopped, all four test-owned tmux sockets disappeared, and subsequent checks found zero listening worker endpoints or surviving marked processes. Raw sources, journals and measurements remain in the ignored run directory. [Device samples][samples] · [Stop receipts][stop] · [Independent cleanup check][second]

[case]: ../../../../tests/instructional/agent-cccc-cuda-coop/cases/four-agent-independent.md
[cooperative]: 20261130-g_594d38fe0997-discovery.md
[meta]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/run-meta.json
[pool]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/pool.json
[gpu]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/gpu.json
[clock]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/timer.json
[doctor]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/doctor.json
[kickoffs]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/kickoffs.json
[cutoff]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/cutoff.json
[extra]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/retained-source-check.json
[second]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/second-view.json
[ranking]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/ranking.json
[scores]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/score-summary.json
[winner]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/winner.cu
[comparison]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/cross-run/results.json
[a]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/cutoff/peer-a/submissions/v3_regs_128thr_8way.cu
[b]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/cutoff/peer-b/submissions/v3_stage_vab.cu
[c]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/cutoff/peer-c/submissions/v2_preload_kq.cu
[d]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/cutoff/peer-d/submissions/v2.cu
[audit]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/native-audit.json
[aa]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/peer-a-activity.json
[ab]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/peer-b-activity.json
[ac]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/peer-c-activity.json
[ad]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/peer-d-activity.json
[samples]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/device-samples.jsonl
[stop]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/stop.json
[first]: ../../../../tmp/cuda-independent/20261130T160119Z-e5ee8fce/evidence/agent-cccc-cuda-coop/four-agent-independent/stop-verified.json
[retired]: ../../../../tmp/cuda-independent/20261130T160614Z-91a0ef37/evidence/agent-cccc-cuda-coop/four-agent-independent/retirement.json
[retired-stop]: ../../../../tmp/cuda-independent/20261130T160614Z-91a0ef37/evidence/agent-cccc-cuda-coop/four-agent-independent/stop.json
