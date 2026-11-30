# Bradford zero-interference confirmation

The [protocol](protocol.json) reserves eight independently witnessed Bradford requests from one physical network. The candidate is the physical-frequency shift solver with the full two-second deadline. The three controls are CP-SAT, compact order-encoded SAT and Choco 6.0.2. Admission starts with an in-memory normalized request. The caller pays for projecting the solver fields, serializing, delivering, solving and checking the proposal against both the normalized constraints and the original directed decimal interference data. Each accepted allocation has zero original-source cost.

Every worker must return an independently verified answer to the same synthetic two-cell request before admission. A primary timeout counts at the two-second deadline. A passing comparison needs all eight candidate answers on time, clean results across all arms, and candidate p95 at most 75% of the lowest baseline p95 in both passes. A pass against entirely censored comparator tails is reported as a lower bound. Each pass comprises 32 requests in four fresh warmed workers. The two passes measure repeated behavior on the same one-city population.

The [source inventory](snapshots/bradford-shift-v1.json) has canonical source-map SHA-256 `9600ac520a15f0189baeabc590d4243c5f7965961d6ec246f6217fe6786467a3`. The [deterministic source archive](snapshots/bradford-shift-v1.tar.gz) has SHA-256 `88cfd38ee35777b4c61f7c2b3a25b94668b0c430c64063f8d678e8b864cfd802`. These pin the candidate, controls, original-data adapter, both checkers, protocol, runner, source manifests, tests and dependency lock. The archive contains no source model or allocation.

## Local verification

Use Python 3.12 with the [locked dependencies](../frequency_repack/requirements.lock). The following exercises synthetic requests, all four real solver backends, large-message watchdog recovery, both independent checks, and public/private evidence separation. No Bradford solver is invoked by this command.

```bash
python -B -m unittest experiments.frequency_cost259_solvers.test_study -v
```

For an authorized confirmation run, the operator needs the [source files from the publisher](../frequency_cost259/README.md) in the documented external cache. The caller keeps proposed allocation bodies under the owner-only private witness cache, with mode 0600 on each file. Public output and both caches must be disjoint. The public run directory contains only hashes, timing, counters, dimensions, verdicts and executable source. Full replay requires that operator’s separately held source and private witness files. A public witness digest authenticates a supplied allocation.

```bash
python -B -m experiments.frequency_cost259_solvers.study run --out /tmp/bradford-confirmation --expected-sources-sha256 9600ac520a15f0189baeabc590d4243c5f7965961d6ec246f6217fe6786467a3
python -B -m experiments.frequency_cost259_solvers.study replay --out /tmp/bradford-confirmation --expected-sha256 "$(cat /tmp/bradford-confirmation/manifest.sha256)"
```

For an independent audit, compare against the separately published manifest digest and invoke replay from the source archive in a fresh directory. The solver process receives only the discrete domains, compact rules, neutral prior and cap. The admission clock excludes the one-time loading and compilation of the source model, cold worker initialization, and post-return cleanup. The 64 MiB limit covers the candidate's C workspace and FFI buffers. Runtime processes, cached input, verifiers and control solvers use additional memory.
