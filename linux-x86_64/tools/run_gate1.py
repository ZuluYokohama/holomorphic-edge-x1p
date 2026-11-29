#!/usr/bin/env python3
"""Gate 1 concurrent pilot runner for Holomorphic Edge Linux x86_64."""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jovin.qualification import guarded
from jovin.evidence import utc_now


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Gate 1 concurrent pilot across Arms A/B/C/D.")
    ap.add_argument("--out", type=Path, default=ROOT / "mission_lab/latest/gate1")
    ap.add_argument("--cases", type=int, default=20, help="Number of frozen Gate 1 cases (1..20)")
    ap.add_argument("--budgets", type=int, nargs="+", default=[1000, 5000, 15000])
    ap.add_argument("--arms", nargs="+", default=["A", "B", "C", "D"])
    ap.add_argument("--seed", type=int, default=424242)
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)

    b = ROOT / "build"
    kernel = ROOT / "kernels/hx1p_adreno_swarm_soa.cl"
    verifier = b / "hhx_wcnf_verify"
    cases = sorted((ROOT / "fixtures/gate1").glob("case-*.wcnf"))[: args.cases]

    runs = []
    max_cpu_entry_us = 0.0
    for case_path in cases:
        for budget in args.budgets:
            for arm in args.arms:
                inc_dir = args.out / "incidents" / f"{case_path.stem}-{budget}ms-{arm}"
                inc_dir.parent.mkdir(parents=True, exist_ok=True)
                cmd = [
                    str(b / "hx1p_gate1"), str(case_path), arm, str(budget),
                    str(args.seed), str(kernel), "f16c_fp32", str(verifier), str(inc_dir)
                ]
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                res = json.loads(proc.stdout.strip()) if proc.stdout.strip() else {"passed": False}
                inc_dir.mkdir(parents=True,exist_ok=True)
                (inc_dir/"stdout.log").write_text(proc.stdout)
                (inc_dir/"stderr.log").write_text(proc.stderr)
                res["case"] = case_path.stem
                res["exit_code"] = proc.returncode
                runs.append(res)
                if res.get("cpu_entry_us", 0.0) > max_cpu_entry_us:
                    max_cpu_entry_us = float(res["cpu_entry_us"])

    passed_runs = sum(1 for r in runs if r.get("passed") and r.get("exit_code") == 0)
    passed = passed_runs == len(runs) and len(runs) > 0

    # Paired comparisons against Arm A
    by_cb = {}
    for r in runs:
        by_cb.setdefault((r["case"], r["budget_ms"]), {})[r["arm"]] = r

    comp_rows = []
    cpu_cost_wins = 0
    cpu_ttff_wins = 0
    for (case, budget), arms_map in sorted(by_cb.items()):
        if "A" not in arms_map:
            continue
        a_curve = arms_map["A"].get("curve") or []
        a_cost = int(a_curve[-1]["cost"]) if a_curve else None
        a_ttff = a_curve[0]["ticks"] if a_curve else None
        for other in ("B", "C", "D"):
            if other not in arms_map:
                continue
            o_curve = arms_map[other].get("curve") or []
            o_cost = int(o_curve[-1]["cost"]) if o_curve else None
            o_ttff = o_curve[0]["ticks"] if o_curve else None
            if a_cost is not None and (o_cost is None or a_cost < o_cost):
                cpu_cost_wins += 1
            if a_ttff is not None and (o_ttff is None or a_ttff < o_ttff):
                cpu_ttff_wins += 1
            comp_rows.append({
                "case": case, "budget_ms": budget, "arm": other,
                "a_cost": a_cost, "other_cost": o_cost,
                "a_ttff_ns": a_ttff, "other_ttff_ns": o_ttff,
            })

    with (args.out / "gate1-comparisons.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["case", "budget_ms", "arm", "a_cost", "other_cost", "a_ttff_ns", "other_ttff_ns"])
        w.writeheader()
        w.writerows(comp_rows)

    report = {
        "schema": "hhx-edge-linux.gate1.v1",
        "timestamp_utc": utc_now(),
        "passed": passed,
        "total_runs": len(runs),
        "passed_runs": passed_runs,
        "max_cpu_entry_us": round(max_cpu_entry_us, 3),
        "cpu_only_cost_wins": cpu_cost_wins,
        "cpu_only_ttff_wins": cpu_ttff_wins,
        "runs": runs,
    }
    (args.out / "gate1.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({
        "gate": 1, "passed": passed, "passed_runs": passed_runs, "total_runs": len(runs),
        "max_cpu_entry_us": round(max_cpu_entry_us, 3),
        "cpu_only_cost_wins": cpu_cost_wins, "cpu_only_ttff_wins": cpu_ttff_wins,
    }, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(guarded(1, main))
