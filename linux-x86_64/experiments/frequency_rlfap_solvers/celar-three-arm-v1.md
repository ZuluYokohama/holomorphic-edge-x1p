# CELAR development, three-arm protocol

The bounded native solver returned an independently checked plan on all seven witnessed CELAR requests in both passes. The compact order-encoded SAT control also solved all seven. CP-SAT returned one timely verified plan per pass. Each of the seven requests comes from the same source network.

| Arm | Verified positives, pass 1 / 2 | Caller p95, pass 1 / 2 |
| --- | ---: | ---: |
| Native C propagation and search | 7 / 7 | 63.99 / 76.05 ms |
| Compact order-encoded SAT | 7 / 7 | 821.58 / 947.70 ms |
| CP-SAT | 1 / 1 | 2,000 / 2,000 ms |

The two development gates passed. No arm returned an invalid plan or reported infeasibility on these witnessed requests. The native high-water mark for used C arena plus FFI buffers was 4,641,828 bytes. Caller p95 includes projection, IPC and both checks. Requests without a verified answer by the two-second deadline incur the full two seconds. The other 36 CELAR entries remain in the source census. This is a development comparison on one network.

The first measurement completed 42 caller trials, but its replay check assumed the C-only arena limit was the entire workspace. The wrapper reserves FFI buffers before assigning the C limit. The corrected replay validates the C allocation limit and FFI bytes together. The reported table comes from two fresh schedules after that check and its regression test were added.

## Independent replay

The immutable [three-arm run](runs/celar-development-v1/manifest.json) has manifest SHA-256 `1543d4dc231e51a2a621b494d09655ba0c04529d6b865eace30dbe28511ef944`. The [complete source snapshot](snapshots/celar-v1-complete-sources.tar.gz) includes the unchanged FCC protocol file imported by the shared timing utilities. That import-time dependency was omitted from the run's internal source inventory. The snapshot adds it to the exact measured sources and has SHA-256 `309116b1ab9118173b7a13af2cef61a14dc9af61f005db7d66460ab452778c63`.

Run from the repository root with the [pinned XCSP3 archive](../frequency_rlfap/README.md) in its default cache. Replay requires Python and the standard library.

```bash
run_dir="$(realpath experiments/frequency_rlfap_solvers/runs/celar-development-v1)"
source_dir="$(mktemp -d)"
tar -xzf experiments/frequency_rlfap_solvers/snapshots/celar-v1-complete-sources.tar.gz -C "$source_dir"
(cd "$source_dir" && PYTHONPATH="$source_dir" python3 -B -m experiments.frequency_rlfap_solvers.study replay --out "$run_dir" --expected-sha256 1543d4dc231e51a2a621b494d09655ba0c04529d6b865eace30dbe28511ef944)
```
