#!/usr/bin/env python3
"""Reproduce the hardware study summary using measured native search intervals."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import median
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from jovin.evidence import sha256_file
from jovin.gate3_stats import summarize
from jovin.oversight import save
from jovin.qualification import audit, lock, read, require
from tools.run_gate3 import reconcile


def measured_interval(result):
    ticks = result["monotonic_raw_ns"]
    start, end = ticks["origin"], ticks["verification_start"]
    require(0 < start <= end <= ticks["verification_end"], "Invalid native search interval")
    return end - start


def summarize_intervals(records):
    rows, comparisons = [], defaultdict(Counter)
    samples = defaultdict(list)
    for cap in records:
        job, result = cap["job"], cap["result"]
        key = (job["arm"], job["budget_ms"])
        elapsed_ns = measured_interval(result)
        reached_budget = elapsed_ns >= job["budget_ms"] * 1_000_000
        row = {**job, "curve": result["curve"], "frequency": result["frequency"], "full_duration": reached_budget,
               "energy_j": cap["energy_j"], "energy_reason": cap["energy_reason"]}
        rows.append(row)
        bucket = comparisons[key]
        bucket["trials"] += 1
        bucket["verified_feasible"] += bool(row["curve"])
        bucket["proved_closed"] += result["closed"]
        bucket["reached_budget"] += reached_budget
        bucket["early_without_proof"] += not reached_budget and not result["closed"]
        bucket["device_dispatches"] += result["gpu"]["dispatches"]
        bucket["with_device_dispatch"] += bool(result["gpu"]["dispatches"])
        bucket["with_energy_measurement"] += row["energy_j"] is not None
        samples[key].append(elapsed_ns / 1e9)
    stats = summarize(rows)
    cohorts = []
    for (arm, budget), counts in sorted(comparisons.items()):
        cohort = next(g for g in stats["groups"] if g["arm"] == arm and g["budget_ms"] == budget and g["family"] == "all")
        cohorts.append({"arm":arm, "budget_ms":budget, **counts, "median_search_seconds":median(samples[(arm,budget)]),
                        **{k:cohort[k] for k in ("wilson_95","km_median_ttff_s","mean_score","mean_normalized_auc",
                                                   "joules","joules_per_verified_witness")}})
    return {"cohorts":cohorts, "cpu_only_cost_wins":stats["cpu_only_cost_wins"],
            "cpu_only_ttff_wins":stats["cpu_only_ttff_wins"], "energy_strata":stats["energy_strata"]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--write", type=Path, help="Optional destination for the reproduced JSON")
    a = p.parse_args()
    root = a.run.resolve()
    with lock(root):
        require(audit(root,deep=True) == [True]*4, "All four qualified stages are required")
        ledger, tag, _, jobs, _, commits, checkpoints, _ = reconcile(root/"gate3")
        result = {"run_id":tag, "analysis_sha256":sha256_file(Path(__file__)), "authenticated_trial_head":ledger.head,"jobs":len(jobs),
                  "live_interruption_slots":sorted(checkpoints), "energy_scope":"NVIDIA board only",
                  "search_interval":"CLOCK_MONOTONIC_RAW from native origin through worker join, before witness replay",
                  **summarize_intervals(commits.values())}
    if a.write: save(a.write, result)
    else: print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
