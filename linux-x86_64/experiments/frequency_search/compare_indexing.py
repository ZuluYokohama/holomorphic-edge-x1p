"""Development profiling for conflict-index construction, without IPC claims."""
import hashlib
import json
from pathlib import Path
import statistics
import time

from experiments.frequency_repack import benchmark
from . import repair


def main():
    cases = benchmark.build_cases(split="development")
    rows = []
    for repeat in range(20):
        for case, oracle in cases:
            for lazy in ((False, True) if repeat % 2 == 0 else (True, False)):
                plans = []
                started = time.monotonic_ns()
                def accept(plan):
                    cost = oracle.verify(plan)
                    if cost != benchmark.check(case, plan):
                        raise ValueError("Checker disagreement")
                    plans.append(cost)
                repair.solve(benchmark.solver_input(case), started + 2_000_000_000, accept, lazy=lazy)
                elapsed = time.monotonic_ns() - started
                rows.append({"repeat": repeat, "case": case["id"], "lazy": lazy,
                             "elapsed_ns": elapsed, "retunes": plans[0] if plans else None})
    for i in range(0, len(rows), 2):
        if rows[i]["retunes"] != rows[i + 1]["retunes"]:
            raise ValueError("Index variants changed search outcome")
    source = Path(__file__).resolve().parent
    report = {"scope": "In-process development profile including request copying and both checks. No process transfer, cold start, held-out region or commercial speed gate is measured.",
              "sources": {name: hashlib.sha256((source / name).read_bytes()).hexdigest()
                          for name in ("repair.py", "compare_indexing.py")},
              "cases_sha256": hashlib.sha256(json.dumps([c for c, _ in cases], sort_keys=True).encode()).hexdigest(),
              "rows": rows,
              "summary": {}}
    for mode in (False, True):
        values = sorted(r["elapsed_ns"] for r in rows if r["lazy"] == mode)
        report["summary"]["lazy" if mode else "eager"] = {
            "requests": len(values), "median_ns": statistics.median(values),
            "p95_ns": values[(95 * len(values) + 99) // 100 - 1]}
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
