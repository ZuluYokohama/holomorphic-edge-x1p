# Early CPU phase guidance

This experiment tests whether changing a few preferred branch signs before the first CPU decision lowers the final verified cost of an Arm D MaxSAT run. The two-second clock includes map preparation. All variants run the qualified GPU swarm, F16C/FP32 Schur worker, incumbent sharing, and subsequent phase guidance.

| Startup mode | Operation after hard-unit propagation |
|---|---|
| `baseline` | Use the solver’s seeded signs. |
| `compute-only` | Solve and rank the full AVX2 rational map and discard the proposals. |
| `diagonal` | Rank variables by the magnitude of `bᵢ/Hᵢᵢ` and apply their signs. |
| `rational` | Solve the full auxiliary system using the AVX2 boundary map, rank its coordinates by magnitude, and apply their signs. |

Active modes select up to the integer part of 10% of the free variables. A zero score has no preference. Global variable ID breaks equal-magnitude ties. The hook writes only sign preferences. The existing branching heap, objective lower bound and proof logic continue to govern search. A trace records the first actual decision that still carries a changed startup sign. Assignment phase saving, later hints, and incumbent replacement invalidate provenance when they take ownership of a sign.

## Study and evidence

Cases ending in `02` supply 12 formulas for instrumentation. Cases `03` through `08` supply 72 formulas for the confirmation. Each formula runs in all four modes twice with paired seeds. The trial order rotates across formulas and reverses for the second seed. The archived protocol, full schedule and fingerprints are sealed before either cohort begins.

Final cost is compared per formula and seed. Within each formula the two seed-level votes are summed, and the sign of that sum gives the case-level vote. The one-sided exact sign test uses the non-tied cases. A candidate must retain feasibility whenever the baseline has a verified witness. Rational must first beat baseline and then diagonal to be selected. Diagonal has its own prespecified comparison against baseline at nominal 5%. The compute-only control measures the cost of preparing a hint. See the [protocol](protocol.json), [control results](results/controls/controls.json), and [full verdict](results/verdict/results.json).

From this directory on the qualified Linux host:

```bash
python3 -B study.py replay
python3 -B test_evaluate.py
```

To run a fresh replication, use `python3 -B study.py run --out ./results-replication`. Reissuing the same run command resumes its schedule from the authenticated prefix. The runner builds against the archived objects, checks both predecessor identities and freezes the effective C/Python ASTs, compiler commands, complete schedule and sources. Mission-Lab seals the inventory. A separately anchored JoVin journal commits each verified trial once with its evidence-tree digest. Replay checks the ledger, reruns the deterministic controls, verifies every credited assignment with the separate WCNF verifier, and derives the verdict again from the captures. Keep the corresponding private `.state/` and staged Mission-Lab records for local replay.

## Observed outcome

The prespecified final-cost rule selected the qualified baseline. All 672 trials returned feasible assignments. Authenticated replay checked 15,399 credited improvements across instrumentation and confirmation.

| Confirmation mode | Cases won / tied / lost against baseline | One-sided nominal p | Median time to first verified witness | Runs with a changed branch before that witness |
|---|---:|---:|---:|---:|
| Baseline | — | — | 0.420 ms | 0/144 |
| Compute-only | 8 / 59 / 5 | 0.291 | 0.753 ms | 0/144 |
| Diagonal | 18 / 41 / 13 | 0.237 | 0.439 ms | 119/144 |
| Rational | 16 / 42 / 14 | 0.428 | 0.747 ms | 117/144 |

Median preparation took 0.013 ms for diagonal and 0.326 ms for rational. Both active modes reached real CPU decisions early enough to affect the first solution. Neither met the 5% final-cost threshold on these 72 formulas. The conditional rational-versus-diagonal test therefore stayed closed. [Confirmation results and per-case votes](results/summaries/confirmation/results.json)
