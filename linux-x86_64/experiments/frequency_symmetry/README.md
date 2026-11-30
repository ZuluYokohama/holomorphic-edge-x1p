# Ordering interchangeable carriers before frequency repair

The four-field planner takes channel domains, absolute-distance hard rules, co-channel and adjacent-channel costs, and an inclusive budget. It finds variables it can safely interchange, orders their channel values, then runs the same bounded seed search and local repair as the earlier native candidate. Detection uses only the admitted request. Source network names and published plans stay outside the solver.

## Preservation of feasibility and cost

For each unordered pair of distinct carriers, the detector records its distinct hard predicates and sums both cost coefficients separately across duplicates and reversed rows. With fewer than 2³² input rows and each coefficient below 2⁶³, a sum fits in 95 bits. The implementation uses 128-bit totals. Each hash lookup compares the complete endpoint and predicate key; equality of costs is checked exactly.

Carriers *u* and *v* can be swapped when their domain bitsets are equal and their hard predicates and cost coefficients to every third carrier also agree. Swapping the mutual pair preserves its absolute channel difference. All self terms have a constant cost or truth value; an unsatisfiable self rule rejects the whole model. It follows that the transposition preserves every assignment's feasibility and objective. When each member can be swapped with a representative, these transpositions generate every permutation in that class. Sorting each class therefore preserves every feasible cost and every threshold decision.

The native seed search enforces a weak ordering on consecutive class members. Equality remains possible. Paired LE/GE arcs propagate domain bounds in both directions, and the local move checks maintain the same directed constraints. These internal operators are unavailable on the external request wire. The reduction preserves the existence of a representative at each quality. Local repair can still time out before reaching one.

Detection runs within the request clock. Its incidence table and class arrays share the same capped C arena as search and repair. The allocator records the high-water mark before it reuses detection scratch space. Packed FFI buffers, including the chain-audit output, also count toward the 64 MiB limit. Python request objects, checkers, and the process runtime use additional memory.

## Checks

The six test methods include exhaustive rescoring of 7,772 assignments on 220 generated weighted problems, yielding 992 canonical feasible representatives and 441 order links. They also cover differing carrier roles, exact aggregate coefficients above 2⁶⁴, equal-channel twins, and one-unit changes that break interchangeability. The sanitized native test checks all 1,922 directed revisions on two sparse signed domains, 5,936 legal forward/reverse local moves, and an end-to-end call through the C ABI. A synthetic caller test exercises both arms and independently validates each private incumbent.

```sh
python3 -B -m unittest experiments.frequency_symmetry.test_engine
```

## Matched engineering result

**Ordering met 0 of 4 quality targets across the two passes. The same binary with ordering disabled also met 0 of 4.** The experiment used previously exposed Swisscom and E-Plus K requests with their original payload hashes, objective thresholds and ten-second caller deadlines. All eight calls returned `UNKNOWN` with no invalid or late proposal or worker error. Each fresh pool passed its positive-cost warmups. Pair order reversed between passes. [Run receipt](opened-ablation-v1.json) · [Earlier four-arm confirmation](../frequency_repair_study/confirmationreport.md)

| Network | Ordering | Detected interchangeable pairs | Seed decisions, passes 1 / 2 | Independently checked best cost, both passes | Required cost |
| --- | --- | ---: | ---: | ---: | ---: |
| Swisscom | Enabled | 139 | 1,858,891 / 1,867,066 | No seed | ≤27.211 |
| Swisscom | Disabled | — | 1,262,145 / 1,295,092 | No seed | ≤27.211 |
| E-Plus K | Enabled | 3 | 267 / 267 | 1.184837383 | ≤0.447226184 |
| E-Plus K | Disabled | — | 267 / 267 | 1.112145936 | ≤0.447226184 |

On Swisscom, 94 pairs, 13 triples and one four-member class produced 123 ordering constraints. Detection took 0.596 and 0.565 ms. Both modes spent their remaining time searching for a first hard-feasible assignment. On K, three pairs produced three constraints in 1.291 and 1.885 ms. Both modes completed over 116,000 repair moves in each pass. The checked final cost was higher with ordering enabled. For each K incumbent, both the original directed-source checker and the normalized checker reproduced the solver’s integer score after the paid request ended. These over-budget vectors remained private and earned no deadline credit.

Maximum combined arena and FFI use with ordering enabled was 970,164 bytes on Swisscom and 2,474,876 bytes on K. With ordering disabled it was 507,576 and 1,551,472 bytes, respectively. The higher Swisscom decision count by the deadline does not measure the remaining search tree. This development result provides neither a time-to-solution improvement nor an independent qualification.

The deterministic 59-file freeze has source-map SHA-256 `047a48851a2a21fcf438b09c98b54416df700f1f416b972e81b7dc495a24f065` and archive SHA-256 `08f9645ba7d419a093ee60f3407d20eb881ee6ef5ed889cbb9fba8a1cedbdfd9`. The result receipt SHA-256 is `2273fa710003f9bfb13010e320dd33b7af2c87f15989a29e44c9edeb4e9b9ad9`. [Source inventory](artifacts/symmetry-v1-source.json) · [Source archive](artifacts/symmetry-v1-source.tar.gz)

To reproduce the matched ablation, extract the frozen sources and execute the command from the extraction. Supply the original public confirmation pass, an authorized local COST259 data cache and a new public output path.

```sh
python3 -B -m experiments.frequency_symmetry.diagnostic \
  --archive /absolute/path/to/symmetry-v1-source.tar.gz \
  --reference /absolute/path/to/frequency_repair_study/runs/independent-confirmation-v1/run-1.json \
  --output /tmp/symmetry-engineering-repeat.json \
  --private "$HOME/.cache/nw-engine-pro/private-symmetry-repeat"
```
