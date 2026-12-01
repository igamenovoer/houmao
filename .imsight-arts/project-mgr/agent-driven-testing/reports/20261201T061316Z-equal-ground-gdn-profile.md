# Matched GPU Profile of Cooperative and Independent GDN Kernels

**The cooperative submission won all 24 paired rounds on the original five workloads.** Peer A’s team submission (v4) measured **0.3773 ms** against **0.4645 ms** for peer B’s independent winner (v3). The paired latency reduction ranged from **15.9% to 22.6%**, with a median of **19.0%**. A v4 was faster on each individual workload in every round. [Official timings][official]

On six previously unseen workloads, A v4 also won the aggregate in **8/8** rounds, with a **25.2%** median paired latency reduction. One workload produced a clear exception across the four finalists. On a mixed ragged batch with initial state, independent peer D’s archived v2 beat both cooperative kernels in **8/8** rounds. [Held-out results][held] · [Per-workload leaders][leaders] · [Interactive case comparison](../../../../tmp/cccc-chat-report/g_594d38fe0997.html#comparison)

## Which Frozen Kernels Were Faster?

The benchmark rebuilt all 17 distinct sources that had passed the original tests. Six screening rounds included every kernel. A v4 beat all 13 independent candidates in every screening round. The next stage took the two fastest sources from each condition and ran all 24 permutations. Each finalist occupied each position six times. [Source hashes and screening protocol][protocol] · [Screening scores][screen] · [Final execution orders][orders]

| Finalist | Original workloads, median (ms) | Original range (ms) | Held-out workloads, median (ms) |
| --- | ---: | ---: | ---: |
| Cooperative A v4, team submission | **0.3773** | 0.3736–0.3892 | **0.3389** |
| Cooperative A v6, private alternative | 0.3774 | 0.3740–0.3808 | 0.3419 |
| Independent B v3, operator selection | 0.4645 | 0.4622–0.4887 | 0.4533 |
| Independent D v2, archived alternative | 0.4719 | 0.4693–0.5100 | 0.4567 |

Both cooperative kernels beat both independent finalists in all 24 original rounds. The two cooperative versions traded places. V4 beat v6 in 10 rounds, and v6 beat v4 in 14. Their overall medians differed by only **0.17 µs**. The earlier single-pass ranking between v4 and v6 was sensitive to timing variation. [Paired round results][official] · [Verification][verify]

## Original Workloads

Each latency column gives the median across 24 rounds. The reduction column gives the median of the 24 within-round percentage reductions. Every workload matched the FP64 reference within the driver’s tolerance and preserved its inputs. [Raw CUDA-event timings][trials] · [Per-workload comparison][official]

| Workload | Cooperative A v4 (ms) | Independent B v3 (ms) | Paired latency reduction |
| --- | ---: | ---: | ---: |
| Balanced prefill | 0.18520 | 0.21655 | 14.7% |
| Ragged prefill with initial state | 0.40200 | 0.46235 | 12.8% |
| Long prefill | 0.51480 | 0.81470 | **36.8%** |
| Odd tail | 0.31285 | 0.35770 | 12.5% |
| Empty and long sequences | 0.64415 | 0.75285 | 14.6% |

## Held-Out Workloads

Six new batches used fresh seeds and sequence lengths chosen before finalist timing finished. The held-out driver changed only its workload table. All 192 workload checks passed across eight order-balanced rounds. A v4 beat the selected B v3 on every workload in every round. D’s ragged-batch win came from a version it had retained before the original deadline. [Prespecified inputs and seeds][held-plan] · [Driver diff][driver-diff] · [Per-workload leaders][leaders]

| Held-out batch | Cooperative A v4 (ms) | Independent B v3 (ms) | Independent D v2 (ms) | Fastest finalist by median |
| --- | ---: | ---: | ---: | --- |
| One sequence of 128 tokens | 0.07415 | 0.11260 | 0.11330 | A v4 |
| One sequence of 1,537 tokens with initial state | 0.77450 | 1.22835 | 1.25025 | A v6 |
| 16 sequences of 64 tokens | 0.14930 | 0.16940 | 0.20345 | A v4 |
| 32 sequences of 32 tokens with initial state | 0.29855 | 0.33410 | 0.35535 | A v4 |
| Eight ragged sequences with initial state, including two empty sequences | 0.57640 | 0.68220 | **0.53565** | **D v2** |
| Two sequences of 2,047 and 2,049 tokens | 1.01875 | 1.61850 | 1.64920 | A v6 |

![Independent kernels on the left and team kernels on the right, with the same eleven workloads in aligned rows. Independent D v2 is fastest on the shaded ragged batch.][figure]

Both panels use the same latency scale. Circles mark the selected kernels, independent B v3 and team A v4. Diamonds mark their alternatives, D v2 and A v6. Each marker shows the median, and its line spans the observed minimum and maximum. In the shaded workload, independent D v2 beat team A v4 by a median **7.2%** in paired measurements. [Held-out raw trials][held-trials]

## What the Hardware Profiles Show

On long prefill, A v4 splits each state row between two threads and launches two blocks per sequence and value head. B v3 assigns an entire row to one thread and launches one block per sequence and value head. Both use 128-thread blocks. [A v4 source][a4] · [B v3 source][b3]

| Nsight Compute metric on long prefill | Cooperative A v4 | Independent B v3 |
| --- | ---: | ---: |
| Blocks launched | 32 | 16 |
| Registers per thread | 168 | 255 |
| Local-memory load sectors | 0 | 3,932,160 |
| Local-memory store sectors | 0 | 3,932,160 |
| Scheduler cycles with an instruction issued | 20.89% | 11.29% |

A v4 exposed more parallel work, issued instructions in a larger fraction of cycles, and avoided the local-memory traffic measured for B v3. That is consistent with its largest official gain occurring on the two-sequence long workload. The implementations also differ in prefetching and memory layout. The profiles measure their combined effect. [All five hardware profiles][hw] · [Native Nsight report for A v4][ncu-a] · [Native Nsight report for B v3][ncu-b]

## Measurement Conditions and Scope

The repeat used one NVIDIA GB10, driver 580.178.04, CUDA 13.0.88 and Nsight Compute 2025.3.1 on 1 December 2026. All 17 source hashes matched the original frozen files. The official driver and API header matched both source runs byte for byte. All kernels used `-O3 -std=c++17 -arch=sm_121 --use_fast_math -DEXTENDED_SHAPES=1`. The benchmark discarded one warmup per source. It used the geometric mean of the workload-specific CUDA-event medians to score each run. Each timed iteration used the same 64 MiB cache flush. [Protocol and build flags][protocol] · [Timing harness][timer-script]

The GPU ran the binaries serially. The four finalists had the same sampled median SM clock of 2,509 MHz and median temperature of 51°C. The monitor detected zero unrelated GPU compute clients during scored timing blocks. All 990 official workload checks passed. Nsight Compute ran separately on the identical binaries with kernel replay, cache flushing enabled and the existing clock policy. Across four sweeps, the profile compared 80 matching middle timed launches from 16 full driver executions. [Block audit][blocks] · [Profiler settings][hw-plan] · [NVIDIA cache-control documentation](https://docs.nvidia.com/nsight-compute/ProfilingGuide/index.html#cache-control) · [Final verification][verify]

These results establish the speed of the frozen implementations on this GPU and these workloads. The experiment contains one development run per communication condition. Measuring how much chat contributed to the difference requires replication at the development-run level. The cooperative transcript separately documents the cross-peer tuning and verification that occurred. [Cooperative development report][coop-report] · [Independent development report][ind-report]

[official]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/timing-summary.json
[protocol]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/protocol.json
[screen]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/screen.json
[orders]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/final-orders.json
[trials]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/timings.jsonl
[blocks]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/blocks.jsonl
[held]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/holdout/summary.json
[held-plan]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/holdout/protocol.json
[driver-diff]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/holdout/driver.diff
[leaders]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/holdout/workload-leaders.json
[held-trials]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/holdout/timings.jsonl
[figure]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/selected-kernel-latencies.png
[hw]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/hardware/summary.json
[hw-plan]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/hardware/plan.json
[ncu-a]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/hardware/s01-1469393f173d.ncu-rep
[ncu-b]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/hardware/s01-1f7cbc605130.ncu-rep
[a4]: ../../../../tmp/unify-managed-agent-interfaces/discovery-tLJsrddQ/evidence/window/cutoff/team/solution.cu
[b3]: ../../../../tmp/cuda-independent/20261130T162251Z-80663df8/evidence/agent-cccc-cuda-coop/four-agent-independent/winner.cu
[verify]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/evidence/verification.json
[timer-script]: ../../../../tmp/cuda-equal-ground/20261201T061316Z/operator/time_kernels.py
[coop-report]: 20261130-g_594d38fe0997-discovery.md
[ind-report]: 20261130T162341Z-four-agent-independent.md
