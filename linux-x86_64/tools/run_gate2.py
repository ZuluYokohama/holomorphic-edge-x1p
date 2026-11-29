#!/usr/bin/env python3
"""Gate 2 bit-exact paired dispatch & guard control runner for Holomorphic Edge Linux x86_64."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jovin.qualification import guarded
from jovin.evidence import utc_now

PAIR_SPECS = [
    ("standard-192", "standard.wcnf", 192, 64, 1001, 64, "-"),
    ("standard-229", "standard.wcnf", 229, 64, 1002, 64, "-"),
    ("small-192", "small.wcnf", 192, 64, 1003, 64, "-"),
    ("small-229", "small.wcnf", 229, 64, 1004, 64, "-"),
    ("wide-192", "wide.wcnf", 192, 64, 1005, 64, "-"),
    ("wide-229", "wide.wcnf", 229, 64, 1006, 64, "-"),
    ("partial-tail-229", "partial-tail.wcnf", 229, 64, 1007, 64, "-"),
    ("stall-192", "stall.wcnf", 192, 64, 1008, 64, "-"),
    ("reverse-standard-192", "standard.wcnf", 192, 64, 1009, 64, "standard.reverse.witness"),
    ("reverse-small-229", "small.wcnf", 229, 64, 1010, 64, "small.reverse.witness"),
]


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Gate 2 bit-exact fused vs. sliced dispatch pairs.")
    ap.add_argument("--out", type=Path, default=ROOT / "mission_lab/latest/gate2")
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)

    b = ROOT / "build"
    kernel = ROOT / "kernels/hx1p_adreno_swarm_soa.cl"
    fx = ROOT / "fixtures/gate2"
    verifier = b / "hhx_wcnf_verify"

    pair_results = []
    all_passed = True
    bit_exact_pairs = 0
    total_trials = 0
    passed_trials = 0

    for label, wcnf_name, chains, sliced_stride, seed, steps, rev_name in PAIR_SPECS:
        wcnf_path = fx / wcnf_name
        rev_arg = "-" if rev_name == "-" else str(fx / rev_name)
        runs = {}
        for mode, stride in (("fused", chains), ("sliced", sliced_stride)):
            total_trials += 1
            out_wit = args.out / f"{label}.{mode}.witness"
            cmd = [
                str(b / "hx1p_gate2"), str(wcnf_path), str(kernel),
                str(chains), str(stride), str(seed), str(steps), rev_arg, str(out_wit)
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            data = json.loads(proc.stdout.strip()) if proc.stdout.strip() else {"passed": False}
            ver_ok = (bool(data.get("found")) == out_wit.is_file() == bool(data.get("witness_written")))
            if data.get("witness_written") and out_wit.exists():
                vp = subprocess.run([str(verifier), str(wcnf_path), str(out_wit)], capture_output=True, text=True)
                ver_ok = ver_ok and vp.returncode == 0
            ok = proc.returncode == 0 and bool(data.get("passed")) and ver_ok
            if ok:
                passed_trials += 1
            data["separate_verify_ok"] = ver_ok
            data["exit_code"] = proc.returncode
            (args.out/f"{label}.{mode}.stderr").write_text(proc.stderr)
            runs[mode] = data

        f_d, s_d = runs["fused"], runs["sliced"]
        exact_match = (
            f_d.get("passed") and s_d.get("passed")
            and f_d.get("found") == s_d.get("found")
            and f_d.get("cost") == s_d.get("cost")
            and f_d.get("winner_chain_id") == s_d.get("winner_chain_id")
            and f_d.get("eval_count") == s_d.get("eval_count")
            and f_d.get("stagnated_at_48") == s_d.get("stagnated_at_48")
            and f_d.get("chain_trace_fingerprint") == s_d.get("chain_trace_fingerprint")
        )
        if label.startswith("stall-"):
            controls = ("baseline_at_32","checked_at_40","checked_at_48","strikes_at_40","strikes_at_48","stagnated_at_48")
            exact_match = exact_match and all(x.get(k)==chains for x in (f_d,s_d) for k in controls)
        if exact_match:
            bit_exact_pairs += 1
        else:
            all_passed = False
        pair_results.append({"pair": label, "fixture": wcnf_name, "bit_exact": exact_match, "fused": f_d, "sliced": s_d})

    report = {
        "schema": "hhx-edge-linux.gate2.v1",
        "timestamp_utc": utc_now(),
        "passed": all_passed and passed_trials == 20 and bit_exact_pairs == len(PAIR_SPECS),
        "total_trials": total_trials,
        "passed_trials": passed_trials,
        "bit_exact_pairs": bit_exact_pairs,
        "total_pairs": len(PAIR_SPECS),
        "pairs": pair_results,
    }
    (args.out / "gate2.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({
        "gate": 2, "passed": report["passed"],
        "passed_trials": passed_trials, "total_trials": total_trials,
        "bit_exact_pairs": bit_exact_pairs, "total_pairs": len(PAIR_SPECS),
    }, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(guarded(2, main))
