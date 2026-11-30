# Swisscom and E-Plus K confirmation

**The candidate failed both confirmation passes.** Local repair, complete weighted search v2, CP-SAT and Choco each returned zero budget-compliant plans on both networks in both passes. All 16 outcomes were `UNKNOWN`, with zero invalid proposals, late proposals, worker errors, false infeasibility claims or worker restarts. All eight independently checked synthetic warmups passed. The two ten-second quality-and-speed gates failed on each network. [Frozen protocol](protocol.json) · [Verdict](runs/independent-confirmation-v1/verdict.json)

## Caller results

Each cell shows the actual seconds until the caller received the result, in pass 1 / pass 2 order. Every result was an `UNKNOWN` response. Each method therefore received the ten-second censoring cutoff for time to a verified plan. None established a measured speed advantage or a lower bound on one. [Pass 1 receipts](runs/independent-confirmation-v1/run-1.json) · [Pass 2 receipts](runs/independent-confirmation-v1/run-2.json)

| Network and exact target | Local repair | Complete weighted v2 | CP-SAT | Choco, 2 GiB heap |
| --- | ---: | ---: | ---: | ---: |
| Swisscom, 310 carriers, ≤27.211 | 10.0008 / 10.0005 | 10.0006 / 10.0005 | 10.0051 / 10.0093 | 10.0009 / 10.0096 |
| E-Plus K, 267 carriers, ≤0.447226184 | 10.0011 / 10.0016 | 10.0019 / 10.0017 | 9.7194 / 9.4133 | 10.0012 / 10.0014 |

The candidate reached different stages on the two networks. On Swisscom, the hard-constraint seed search made 1,198,372 and 1,301,991 decisions. It completed no seed in either pass and made zero repair moves. On K, both passes completed a seed after 267 decisions. After 103,124 and 103,960 moves, respectively, both reported a best internal interference score of 1.112145936, above the required 0.447226184. These are solver counters. Neither pass submitted a K allocation to the independent checker. The candidate's peak combined C arena and FFI buffer use was 1,537,076 bytes in each pass, compared with 1,706,388 bytes for complete weighted v2. Those figures exclude process, model and verifier memory. [Per-request telemetry](runs/independent-confirmation-v1/run-1.json)

## Scope and replay

The run used the published 51-file freeze at commit `bf017b9a365cd4ec1efc8d4206a2de4adacfc217`. Two fresh worker pools completed the prespecified schedules. A separate standard-library replay from a clean extraction reconstructed each request from the original private COST259 cache, validated all warmup receipts, and reproduced both failed per-network gates and the aggregate verdict. There were zero primary witness vectors to replay. The run manifest SHA-256 is `df9492dbf1760bbeb65c7dbd1b13254916519aad374e5b52da000f4622026c56`. [Run manifest](runs/independent-confirmation-v1/manifest.json) · [Frozen source archive](snapshots/repair-positive-v1.tar.gz)

Swisscom and E-Plus K are now exposed engineering cases. Changes informed by these results require new independent confirmation inputs. Each network contributed one historical request per pass; this experiment measured neither operator value nor deployment cost.
