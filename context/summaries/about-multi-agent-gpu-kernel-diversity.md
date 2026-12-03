# Multi-Agent Diversity Collapse and GPU Kernel Diversity Measurement

This note is written for engineers and researchers who build or evaluate multi-agent code generation and GPU kernel optimization systems. First, it summarizes why multi-agent debate (MAD) suppresses output diversity in open-ended tasks. Next, it surveys how to measure diversity when agents generate many GPU kernel implementations for the same programming task.

## Background: Why Multi-Agent Debate Suppresses Diversity

In *Creative Generation via Multi-Agent Debate: Does Debate Suppress Diversity?* (Nguyen et al., 2026), the authors study a tension that appears when standard MAD moves from factual reasoning to open-ended creative tasks. Factual tasks have a single right answer, so driving agents toward consensus improves accuracy. Creative tasks such as scientific ideation, argumentative writing, physical problem-solving, and creative writing have no single ground truth. Under a fixed prompt, a strong system must achieve high instance-level quality and high inter-session diversity across independent runs. The authors measure semantic diversity with the Vendi Score (Friedman and Dieng, 2022) and lexical diversity with Div-BLEU.

Experiments across four benchmarks (`LiveIdeaBench`, `AAE`, `MacGyver`, and `Arena Hard v2.0`) and four model scales (3B to 32B) expose a consistent trade-off. Standard homogeneous MAD (`Homo MAD`) raises instance-level quality over single-agent baselines (`Direct`, `Self-Refine`) and non-debate aggregation (`Voting`), and its quality continues climbing across debate rounds. Yet the same inter-agent convergence lowers inter-session diversity, often below single-agent `Direct` generation. Adding more debate rounds ($R$) or more agents ($N$) reduces diversity monotonically.

Two control findings pinpoint the cause of collapse. First, `Voting` runs the exact same LLM judge over $N$ independent responses without debate and keeps diversity close to `Direct`, proving that consensus selection is not the driver. Second, assigning static domain personas (`Hetero MAD`, such as Economist or Lawyer) or instantiating agents from five distinct model families (`multi-model MAD`) still exhibits debate-induced convergence compared to non-debate voting.

The paper links cross-run homogenization to **intra-session diversity decay**, the shrinking semantic spread among agents inside one debate session. Two mechanisms erode intra-session spread:

- **Identity drift**: agents start from identical prompts and differ only by sampling randomness, so repeated peer synthesis pulls every agent toward the same generic midpoint.
- **Majority pull**: full peer connectivity exposes every agent to all $N - 1$ peers, letting high-probability mainstream viewpoints override minority directions; larger $N$ amplifies this pull while adding little quality.

Because every independent session undergoes the same convergence dynamic in isolation, each session compresses its candidate pool into the same high-probability region before the judge picks a winner. Proposition 1 in Nguyen et al. (2026) argues that once the prompt is fixed, the final judge cannot recover cross-run diversity from a collapsed candidate pool. Preserving intra-session diversity is therefore a necessary condition and the primary controllable lever for inter-session diversity.

To counter both failure modes at inference time, the authors introduce **Creative-MAD**, pairing **Cognitive Lens Assignment (CLA)** with **Embedding-based Peer Selection (EPS)**. CLA counters identity drift by giving each agent a persistent processing mode (Analytical, Emotional, Critical, Analogical, or Practical) reinforced at every round. These lenses define *how* an agent thinks rather than *what* domain persona it plays. EPS counters majority pull by embedding responses with `all-MiniLM-L6-v2` and showing each agent only its $k = 2$ most semantically distant peers. Across the four benchmarks, Creative-MAD matches standard MAD on rubric scores, win rates, and human quality checks while lifting semantic and lexical diversity by roughly 23% to 26% over `Homo MAD`. Shrinking each agent's peer context from $N - 1$ peers to $k = 2$ also cuts input tokens by about 30%, offsetting the CPU embedding step and keeping latency near standard MAD.

```mermaid
flowchart TD
    subgraph Standard["Standard MAD Collapse Loop"]
        A1["Identical Prompts"] --> B1["Identity Drift"]
        A2["Full Peer Pool (N-1 Peers)"] --> B2["Majority Pull"]
        B1 --> C1["Intra-Session Diversity Decays"]
        B2 --> C1
        C1 --> D1["Candidate Pool Collapses to One Mode"]
        D1 --> E1["Judge Selects from Narrow Pool"]
        E1 --> F1["Low Inter-Session Diversity"]
    end

    subgraph Creative["Creative-MAD Interventions"]
        G1["Cognitive Lens Assignment (CLA)"] --> H1["Persistent Processing Anchors"]
        G2["Embedding-Based Peer Selection (EPS, k=2)"] --> H2["Cross-Perspective Friction"]
        H1 --> I1["Sustained Intra-Session Spread"]
        H2 --> I1
        I1 --> J1["Diverse Candidate Pool Across Runs"]
        J1 --> K1["High Inter-Session Diversity at Parity Quality"]
    end
```

Three caveats limit how far Creative-MAD transfers directly to coding tasks:

- **Constraint and format drift (Appendix L)**: part of Creative-MAD's diversity comes from agents abandoning a literal reading of the prompt, such as turning a physical tool puzzle or a haiku request into a philosophical essay. Encouraging divergence carries clear risk whenever strict functional or format constraints apply.
- **Fixed-prompt, single-winner scope**: the paper holds the prompt fixed across runs and collapses every session to one judge-selected winner. Per-run prompt resampling, multi-winner retention, and diversity-aware post-training remain orthogonal levers.
- **Implicit mode-alignment assumption**: Proposition 1 assumes independent sessions collapse toward the *same* dominant semantic mode rather than distinct random modes; the authors support this assumption empirically with PCA density plots (Figure 4) showing tight overlap across `Homo MAD` runs.

## Why Measuring GPU Kernel Diversity Differs from Prose

Transferring diversity evaluation from open-ended prose to a fixed programming task such as a CUDA or Triton kernel changes what diversity means. Every valid solution must compute the **exact same mathematical function** within numerical tolerance. Diversity no longer measures whether outputs express different meanings; it measures whether implementations explore distinct algorithms, memory hierarchies, and hardware schedules.

Two rules govern any sound kernel diversity metric:

1. **Correctness gating is mandatory.** Measuring diversity over unverified outputs rewards compilation failures, race conditions, and wrong math. Shypula et al. (2025) formalize this requirement as **effective semantic diversity**, restricting diversity measurement to candidates that clear a quality bar. For GPU kernels, that gate requires compilation plus numerical verification across multiple input shapes, data types, and edge cases (following practices in KernelBench, Ouyang et al., 2025).
2. **Surface text similarity misleads in both directions.** Renaming variables, rewriting comments, or adding dead code inflates text-level distance even when `nvcc` or `ptxas` compiles both programs to identical machine instructions. Changing a few lines, such as switching a block reduction to warp shuffles, adding `cp.async`, or changing tile sizes from `32` to `128`, produces a tiny source diff yet creates a completely different hardware execution profile.

## Five-Layer Representation Stack for GPU Kernel Diversity

Literature from LLM code evaluation, compiler analysis, and Quality-Diversity (QD) kernel search maps generated kernels across five abstraction layers. Moving up the stack trades low evaluation cost for stronger alignment with actual GPU execution.

```mermaid
flowchart TD
    L1["Layer 1: Source Text and Syntax (Div-BLEU, CodeBLEU, AST, PDG)"] --> L2["Layer 2: Learned Algorithmic Space (CodeXEmbed, CodeX-SFT, LLM Judge)"]
    L2 --> L3["Layer 3: Optimization Strategy Grid (Memory x Algorithm x Sync)"]
    L3 --> L4["Layer 4: Compiler IR, PTX, and SASS (Opcodes, CFG, Registers, Smem)"]
    L4 --> L5["Layer 5: Dynamic Hardware Profile (NCU Counters, Roofline, Shape Speedups)"]

    L2 --> Online["Online Search Steering (Peer Selection, Archive Insertion, Novelty Filtering)"]
    L3 --> Online
    L4 --> Online

    L4 --> Offline["Offline Evaluation (Effective Vendi Score, QD-Score, Portfolio Gain)"]
    L5 --> Offline
```

### Layer 1: Lexical and Syntactic Source Metrics

Surface metrics quantify token or parse-tree dissimilarity directly from source files. Common choices include `1 - Self-BLEU` (Div-BLEU), `1 - CodeBLEU` (Ren et al., 2020), normalized AST tree-edit distance, and AST subtree histograms. Program Dependency Graphs (PDGs) go one step deeper by encoding control and data flow after stripping comments and normalizing identifiers. These metrics run cheaply on CPU and need no compilation. On GPU kernels, however, they remain brittle against cosmetic edits and miss critical tuning parameters that drastically shift occupancy, register pressure, or Tensor Core utilization.

### Layer 2: Learned Semantic and Algorithmic Embeddings

Dense code embeddings capture higher-level algorithmic differences, such as two-pass softmax versus online single-pass softmax or naive tiled GEMM versus split-K GEMM, without hand-crafted rules. Two recent frameworks illustrate how researchers use this layer:

- **DivAlgo** (Jangra and Muresan, 2026) benchmarks PDGs, `CodeXEmbed-2b`, and an ensemble of six frontier LLM judges on algorithmic similarity. The authors then distill a compact similarity encoder (`CodeX-SFT`) and compute an embedding-based Vendi Score ($\mathrm{Vendi}_{\text{CodeX-SFT}}$) over solution sets.
- **ShinkaEvolve** (Lange et al., 2025) embeds only the mutable code regions during evolutionary search. Candidates whose maximum cosine similarity against the archive exceeds $\eta = 0.95$ trigger novelty rejection, with an LLM judge deciding borderline cases.

For GPU kernels, stripping comments, docstrings, and host-side PyTorch glue so the encoder sees only normalized device kernel bodies removes boilerplate bias. Even after cleanup, general code embeddings can still under-weight low-level hardware idioms unless fine-tuned on kernel pairs.

### Layer 3: Kernel-Specific Behavioral Descriptors

Quality-Diversity algorithms such as **MAP-Elites** (Mouret and Clune, 2015) map every solution into an explicit low-dimensional space of domain behaviors and retain the fastest elite in each grid cell. **KernelFoundry** (Wiedemann et al., 2026) adapts this approach to GPU kernels with a deterministic $4 \times 4 \times 4 = 64$-cell grid. Static pattern matching over CUDA and SYCL constructs assigns each kernel coordinates along three optimization axes:

- **Memory access pattern ($d_{\text{mem}} \in \{0, 1, 2, 3\}$)**: `0` for scalar, strided, or uncoalesced access; `1` for coalesced or vectorized loads (`float4`); `2` for shared or local memory with explicit tiling; `3` for a multi-level hierarchy combining shared memory, register blocking, and prefetching.
- **Algorithmic structure ($d_{\text{algo}} \in \{0, 1, 2, 3\}$)**: `0` for direct PyTorch translation; `1` for fused single-pass operations; `2` for reformulated algorithms such as online normalization or Flash patterns; `3` for asymptotically improved or novel algorithms.
- **Parallelism coordination ($d_{\text{sync}} \in \{0, 1, 2, 3\}$)**: `0` for embarrassingly parallel execution; `1` for work-group barriers (`__syncthreads`); `2` for warp or sub-group primitives such as shuffles and reductions; `3` for global coordination via atomics or multi-pass synchronization.

Behavioral grids directly measure whether agents explore distinct GPU optimization strategies rather than tweaking one template. Keeping elites per cell also preserves slower stepping-stone designs until later edits make them competitive. The main drawback is ontology rigidity: genuinely novel hardware tricks outside the chosen axes do not create new cells.

### Layer 4: Compiler IR, PTX, and SASS Fingerprints

Lowering each valid kernel to LLVM IR, PTX, or SASS (via `nvcc --ptx`, `cuobjdump`, or Triton IR dumps) uses the compiler as a semantic canonicalizer. Compiler passes such as dead-code elimination, constant folding, and loop unrolling strip away superficial source differences. Normalizing virtual register names (`%r1`, `%f1`) and branch labels removes naming noise. From canonicalized IR, three concrete feature families emerge:

- **Static resource signature**: registers per thread, static and dynamic shared memory bytes, local-memory spill bytes, and launch bounds.
- **Opcode histograms and n-grams**: normalized frequency distributions over core instructions (`ld.global.nc`, `cp.async`, `ldmatrix`, `mma.sync`, `shfl.sync`, `bar.sync`, `atom`), compared with Jensen-Shannon divergence or cosine distance.
- **Control-Flow Graph (CFG) structure**: loop nesting depth, branch and predicate structure, or Weisfeiler-Lehman graph kernels over the PTX CFG.

If two agents write syntactically distant CUDA sources that compile to nearly identical PTX, Layer 4 exposes the collapse immediately. This layer also surfaces silent compiler failures, such as unexpected register spills or unvectorized loads, that source inspection misses.

### Layer 5: Dynamic Hardware Counters and Performance Regimes

Profiling valid kernels on target hardware captures true behavioral diversity in silicon. Two complementary profiling views apply to GPU kernels:

- **Hardware counter space**: NVIDIA Nsight Compute (`ncu`) or CUPTI collects a normalized feature vector per kernel covering arithmetic intensity (FLOPs per DRAM byte on the Roofline), achieved occupancy, DRAM/L2/L1 bandwidth and cache hit rates, shared-memory bank conflicts, branch divergence, and warp stall reasons (long scoreboard, barrier, or math-pipe throttle). Kernels occupying distinct bottleneck regimes, such as latency-bound versus shared-memory-bound versus Tensor-Core-bound, represent genuine execution diversity.
- **Cross-shape performance profile**: benchmarking every kernel across a grid of input shapes and data types yields a normalized speedup vector per kernel. Two implementations that win on different shape regimes (for example, small-batch decoding versus large-batch prefill) deliver operationally valuable diversity that supports runtime dispatch and autotuning.

Hardware profiling is the slowest layer to compute, so it works best offline after functional filtering and IR deduplication.

## Set-Level Diversity Aggregators

Representations from Layers 1 through 5 map each individual kernel $k_i$ ($i = 1, \dots, M$) to a vector, graph, or grid cell. Summarizing diversity across the entire pool requires a set-level aggregator matched to the evaluation goal.

| Aggregator | Definition | What It Measures | Best Paired With |
| :--- | :--- | :--- | :--- |
| **Vendi Score** (Friedman and Dieng, 2022) | $\mathrm{VS} = \exp(-\operatorname{tr}(\bar{K}\log\bar{K}))$, where $\bar{K} = K / M$ | Effective number of distinct kernels ($1$ to $M$); penalizes clustered duplicates via the full eigenspectrum | Layer 2 embeddings, Layer 4 PTX opcode or CFG kernels, Layer 5 NCU similarity |
| **Effective Diversity** (Shypula et al., 2025) | Vendi Score restricted to valid kernels (`correct == True`, optionally `speedup >= p`) | Usable diversity, preventing broken or slow kernels from inflating the score | Any similarity kernel $K$ after verification |
| **Archive Coverage and QD-Score** (Mouret and Clune, 2015; Wiedemann et al., 2026) | $\text{Cov} = \frac{\lvert\text{occupied cells}\rvert}{\lvert\text{total cells}\rvert}$; $\text{QD} = \sum_{c}\text{fitness}(\text{elite}_c)$ | Joint breadth of optimization niches and peak speedup within each niche | Layer 3 behavioral descriptor grids |
| **Quality-Weighted DPP Volume** | $\log\det(L)$ with $L_{ij} = q_i K_{ij} q_j$ | Joint quality-diversity volume; doubles as a selector for diverse parent sets | Layer 4 or 5 similarity paired with speedup quality $q_i$ |
| **Cross-Shape Portfolio Gain** | $\mathbb{E}_{s \sim \mathcal{S}}[\max_i \text{speedup}(k_i, s)] - \max_i \mathbb{E}_s[\text{speedup}(k_i, s)]$ | Operational payoff of kernel diversity across input shapes $\mathcal{S}$ compared to any single best kernel | Layer 5 multi-shape latency benchmarks |

Using the Vendi Score instead of mean pairwise distance matters whenever agents collapse into two or three tight clusters. Mean pairwise distance can remain moderate across two identical clusters of ten kernels each, whereas the Vendi Score reflects the true effective count near two. Portfolio speedup gain complements structural and hardware metrics by answering a practical engineering question: does maintaining a diverse pool beat keeping only the single fastest kernel once input shapes vary?

## Recommended Measurement Pipeline for Multi-Agent Kernel Systems

Evaluating or steering a multi-agent GPU kernel generator works best as a three-stage pipeline that separates fast search-time signals from thorough offline auditing:

1. **Gate and canonicalize first**: compile every candidate, verify numerical correctness across multiple input shapes and dtypes, and record the valid pass rate separately. Strip comments, normalize identifiers, and lower passing kernels to PTX so broken programs and cosmetic clones never enter diversity calculations.
2. **Use cheap static signals for online search steering**: during multi-agent debate or evolutionary rounds (analogous to Creative-MAD's EPS or MAP-Elites), combine Layer 3 strategy coordinates (memory, algorithm, and synchronization cells), Layer 4 PTX resource and opcode histograms, and stripped-body Layer 2 code embeddings. Distance in this hybrid static space lets an orchestrator route semantically and structurally distant peers to each agent or reject near-duplicate mutations without paying Nsight profiling cost every iteration.
3. **Report a multi-layer suite for offline evaluation**: evaluate whether a multi-agent protocol avoids diversity collapse using four complementary numbers on valid kernels: Effective Vendi Score in PTX/IR space (compiled structural spread), Effective Vendi Score in code-embedding space (high-level algorithmic spread), QD-Score and cell coverage over a hardware-optimization grid (strategy breadth weighted by speedup), and NCU counter Vendi Score paired with Cross-Shape Portfolio Gain (silicon execution spread and dispatch value).

## References

- Friedman, Dan, and Adji Bousso Dieng (2022). *The Vendi Score: A Diversity Evaluation Metric for Machine Learning*. [arXiv:2210.02410](https://arxiv.org/abs/2210.02410) (published in TMLR, 2023).
- Jangra, Anubhav, and Smaranda Muresan (2026). *DivAlgo: A Systematic Evaluation of Algorithmic Diversity for Code Generation Models*. [arXiv:2610.19157](https://arxiv.org/abs/2610.19157).
- Lange, Robert Tjarko, Yuki Imajuku, and Edoardo Cetin (2025). *ShinkaEvolve: Towards Open-Ended and Sample-Efficient Program Evolution*. [arXiv:2509.19349](https://arxiv.org/abs/2509.19349).
- Mouret, Jean-Baptiste, and Jeff Clune (2015). *Illuminating Search Spaces by Mapping Elites*. [arXiv:1504.04909](https://arxiv.org/abs/1504.04909).
- Nguyen, Tien Anh, Khanh-Binh Nguyen, Van Dai Do, Svetha Venkatesh, and Hung Le (2026). *Creative Generation via Multi-Agent Debate: Does Debate Suppress Diversity?* [arXiv:2609.00683](https://arxiv.org/abs/2609.00683).
- Ouyang, Anne, Simon Guo, Simran Arora, Alex L. Zhang, William Hu, et al. (2025). *KernelBench: Can LLMs Write Efficient GPU Kernels?* [arXiv:2502.10517](https://arxiv.org/abs/2502.10517).
- Ren, Shuo, Daya Guo, Shuai Lu, Long Zhou, Shujie Liu, et al. (2020). *CodeBLEU: A Method for Automatic Evaluation of Code Synthesis*. [arXiv:2009.10297](https://arxiv.org/abs/2009.10297).
- Shypula, Alexander, Shuo Li, Botong Zhang, Vishakh Padmakumar, Kayo Yin, et al. (2025). *Evaluating the Diversity and Quality of LLM Generated Content*. [arXiv:2504.12522](https://arxiv.org/abs/2504.12522).
- Wiedemann, Nina, Quentin Leboutet, Michael Paulitsch, Diana Wofk, and Benjamin Ummenhofer (2026). *KernelFoundry: Hardware-Aware Evolutionary GPU Kernel Optimization*. [arXiv:2603.12440](https://arxiv.org/abs/2603.12440).
