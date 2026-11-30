# Frequency-planning pilot requirements

**The shift solver passed the technical gate for a Bradford-like evaluation on Linux.** It is ready for a scoped trial with a spectrum-planning vendor or embedded-radio team. Qualification on a buyer's networks, device and production planning workflow remains open. [Frozen verdict](../frequency_cost259_solvers/runs/bradford-confirmation-v1/verdict.json)

A spectrum-planning software vendor can evaluate this Linux C11 backend as a feasibility engine for batches of channel plans. An embedded-radio engineering team can evaluate it on devices that make local planning decisions with a fixed solver memory budget. Both pilots need the buyer’s own frequency domains, separation rules, incumbent planning tool and independent checker. A buyer must specify which plans count as equally usable, including required reservations and fixed channels. The current shift engine supports neutral-retune feasibility and the absolute-distance relations `=`, `>` and `!=`. For weighted interference and retune budgets, use the corresponding objective-specific checker and require target-quality service evidence on the buyer’s workload. [Kernel interface and memory accounting](README.md)

## What has been measured

Arc consistency, reversible domain pruning and bit-set propagation are established constraint-programming techniques. This implementation evaluates exact-distance support with word shifts, strict minimum separation with the neighboring domain's extrema, and forbidden exact separation with the intersection of excluded values. It stores domain changes on a reversible trail. The contribution tested here is the cost of those operations within the implemented search and memory budget. Patentability remains unassessed. [Mackworth, *Consistency in Networks of Relations*](https://www.cs.ubc.ca/~mack/Publications/AI77.pdf) · [Demeulenaere et al., *Compact-Table*](https://arxiv.org/abs/1604.06641)

In the opened seven-case CELAR ablation, the two native representations produced identical verified plan digests, decision counts and arc revisions in all 56 paired comparisons. Across cases, the median ratio of table time to shift time was 6.27 on identical prepacked C inputs and 2.00 from the Python adapter through independent verification. All 112 calls returned valid plans within two seconds. This isolates implementation cost on the measured development cases. It covers the equality and strict-distance workload. The excluded-distance operator has separate correctness tests. The 64 MiB bound covers packed C inputs, output and search workspace. Deployment acceptance also requires measuring peak process RSS, the host adapter, verification and other radio firmware allocations. The measurements cited here were made on Linux, on a CPU. [Ablation data and method](README.md#opened-celar-development-comparison) · [Raw ablation](celar-ablation.json)

The predecessor table-based native engine missed both runs of the prespecified GRAPH confirmation gate against external controls. The opened CELAR ablation measures a different comparison. A claim about a deployment requires a fresh result against the strongest qualifying control in that deployment class. [GRAPH verdict](../frequency_rlfap_solvers/runs/graph-confirmation-choco-v2/verdict.json)

Home Wi-Fi Planner 0.1.4 ranks allowed 2.4 GHz channels for one 20 MHz router using signal-quality observations and a rectangular overlap model. Its paired survey can retry cached observations while preserving the original survey and requires newer readings for a live comparison. The Ubuntu package was reproducible and all 17 model, native and accessibility tests passed on synthetic observations. A consumer trial still needs real surveys of task completion, repeat use and any measured radio effect. Multi-access-point planning and integration of the native Shift solver into this desktop workflow need separate validation. [Home Wi-Fi Planner 0.1.4](../../desktop/wifi_planner/README.md)

## Buyer acceptance criteria

| Requirement | Recorded acceptance evidence |
| --- | --- |
| Comparable decisions | Freeze the buyer's rule version, quality threshold, existing production planner, device, worker count and representative demand mix before tuning. Keep entire deployment topologies together. Record cold startup and warm operation separately. |
| Feasibility claims | Independently check every delivered plan on the buyer's original data. Require zero invalid plans presented as feasible and zero unsupported infeasibility claims. A timeout or exhausted workspace returns an unresolved status. Record invalid input, misses and resource limits in the full request denominator. |
| Latency claims | Time from caller request to independently checked usable answer, including transfer, search and verification. Require zero out-of-deadline answers counted as on time. Report audited raw timings, verified coverage and per-topology p50/p95 in repeated paired runs against the strongest eligible baseline. Use the research threshold of at least a 25% lower p95 with equal or higher timely coverage and equal quality in each scoped deployment class. A different buyer SLO must be frozen before seeing its held-out results. |
| Scope and operational fit | Identify the topology, channel widths, hardware, concurrency and acquisition assumptions attached to any claim. Qualify each proposed deployment class on untouched buyer-owned inputs. For embedded hardware, record peak RSS, worst observed interruption/timeout behavior and the fraction of requests exceeding the available memory. |
| Buyer value | Record both plans completed by the operating deadline and the elapsed analyst wait actually displaced. A pricing or savings claim requires buyer workload volume, staffing assumptions and deployment cost. Record the source of each buyer assumption. |

## Bradford confirmation

The eight witnessed requests vary the offered load or propagation model on **one physical network**. Two passes of four methods produced 64 timed requests on an Intel Core i7-7700HQ Linux x86-64 host. The caller paid for constructing the solver payload from the admitted model, serialization, transfer, search and independent checking of the exact decimal interference sum. With eight requests the nearest-rank p95 is the slowest result. [Run setup](../frequency_cost259_solvers/runs/bradford-confirmation-v1/setup.json) · [Full confirmation report](../frequency_cost259_solvers/bradford-confirmation-v1.md)


| Measure | Pass 1 | Pass 2 |
| --- | ---: | ---: |
| Shift plans at zero cost, independently verified within two seconds | 8/8 | 8/8 |
| Choco / CP-SAT / order-encoded SAT timely plans | 6/8 / 0/8 / 0/8 | 6/8 / 0/8 / 0/8 |
| Shift p95 caller latency | 1,375.505 ms | 1,396.518 ms |
| p95 for each of the three controls | Right-censored at 2,000 ms | Right-censored at 2,000 ms |
| Lower bound on shift p95 reduction versus the fastest control | 31.22% | 30.17% |
| Invalid allocations, worker errors, false infeasibility reports | 0 | 0 |

Both passes cleared the prespecified 25% threshold under the **censored lower-bound** rule. The true completion time for each missed plan is unknown. The maximum measured C search arena plus packed FFI buffers was **18,683,544 bytes** under the 67,108,864-byte limit. The eight Bradford cases exercise strict separation. Equality, excluded-distance coverage and the cost of other domain shapes have separate evidence. COST permits developing and evaluating frequency-planning methods. Use buyer-owned or separately authorized inputs for a production pilot. [Pass 1 receipts](../frequency_cost259_solvers/runs/bradford-confirmation-v1/run-1.json) · [Pass 2 receipts](../frequency_cost259_solvers/runs/bradford-confirmation-v1/run-2.json) · [Source audit and terms](../frequency_cost259/README.md)

## Cost and deliverables for a buyer pilot

An illustrative pilot budgets one engineer for **32 hours at a loaded $120/hour, or $3,840**. This estimate assumes access to one buyer-owned device or host, an existing incumbent planner and exportable input data from two untouched buyer topologies. It covers engineering labor. Any hardware purchases, buyer integration work beyond that scope or cloud charges need separate estimates.

| Work | Hours | Deliverable |
| --- | ---: | --- |
| Agree on supported rules and inputs | 4 | Signed-off input inventory, quality definition, deployment classes, deadline, case split and frozen acceptance protocol |
| Integrate both engines and the buyer checker | 12 | Repeatable adapters, independent checks and fixtures covering required, forbidden and reserved channels |
| Execute the paired evaluation on target hardware | 12 | Coverage and p50/p95 by topology; cold and warm latency, peak RSS, native workspace, failures, restarts and private replay receipts |
| Review economics and scope with the buyer | 4 | Accept/reject decision per deployment class and a cost model using actual batch throughput, wait time and resource charges |

## Value of shorter what-if batches

Across the eight equally weighted Bradford requests, Shift's **mean** caller times were **0.744376 s** and **0.705454 s**. Charging Choco exactly two seconds for each of its two misses gives means of **1.523443 s** and **1.525134 s**, the lowest cutoff-charged means among the controls. The differences were **0.779067 s** and **0.819680 s** per request. They are lower bounds on the advantage in time to a verified result if missed plans eventually complete. Under a strict stop-at-two-seconds policy, the same calculation describes capped waiting time and must be read alongside the six-of-eight Choco coverage. [Pass 1 receipts](../frequency_cost259_solvers/runs/bradford-confirmation-v1/run-1.json) · [Pass 2 receipts](../frequency_cost259_solvers/runs/bradford-confirmation-v1/run-2.json)

Suppose a buyer schedules **20 serial batches of 1,200 scenarios per month**, an engineer would otherwise be blocked for **50%** of the saved time, and the loaded labor cost is **$120/hour**. Applying the two measured mean differences separately gives **15.58 or 16.39 minutes of batch elapsed time saved** per 1,200 scenarios. The corresponding monthly engineer capacity is approximately **$312 or $328**, calculated as `20 × 1,200 × mean seconds saved × 0.5 × $120 / 3,600`. These scenarios assume the Bradford workload mix transfers to the buyer, which the pilot must test. An unattended batch has zero waiting-time labor value under this model. A concurrent service must measure elapsed time to its last required verified plan at actual concurrency. Cloud billing needs CPU and memory occupancy plus evidence that paid capacity was released.

## Current extension and actual buyer evidence

**The positive-interference extension did not qualify for a target-quality pilot.** After the four Siemens development cases, the frozen experiment admitted one Swisscom scenario and one E-Plus K scenario. In both passes local repair, complete weighted native search, CP-SAT and Choco all returned `UNKNOWN` within their ten-second search policy. There were zero accepted allocations from 16 primary calls, zero invalid assignments and zero worker errors. The Swisscom repair search never obtained an initial hard-feasible assignment. On K it obtained a seed and completed more than 103,000 one-variable moves in each pass. Its internal best scores have no corresponding published vector for independent verification. [Confirmation report](../frequency_repair_study/confirmationreport.md) · [Sealed verdict](../frequency_repair_study/runs/independent-confirmation-v1/verdict.json)

For a buyer who needs positive-cost optimization, record the buyer’s usable quality target and latency requirement before the trial, then measure both directly. The two separately supplied confirmation topologies are now open for engineering diagnosis. Their city locations are undisclosed and K shares a contributor with Bradford. Future changes to the seed search or move neighborhood require unseen evaluation inputs for a new qualification claim. The earlier Bradford technical pass continues to support a pilot confined to its measured zero-interference feasibility scope. [Objective and provenance](../frequency_cost259/weighted-extension.md) · [Bradford feasibility verdict](../frequency_cost259_solvers/runs/bradford-confirmation-v1/verdict.json)

Use the [paired operator trial kit](commercial_pilot/README.md) to record a buyer's original checker results, actual analyst blocking intervals, elapsed batch completion, observed workload volume, deployment cost and decision. The evaluator retains missing and failed cases and requires a frozen coverage criterion. Equivalent-work waiting comparisons require both methods to deliver the complete scoped work on time. Its commercial conclusion requires a documented scoped buyer acceptance or measured cost recovery. The repository includes blank templates and synthetic tests; no actual buyer evidence has been collected.
