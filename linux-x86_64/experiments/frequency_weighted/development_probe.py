"""Diagnostic in-process native calls on development inputs; not a service comparison."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
from time import monotonic_ns

from experiments.frequency_cost259 import weighted
from . import engine

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def run(output):
    if output.exists():
        raise FileExistsError(output)
    baseline_path = HERE / "development-probe-v1.json"
    baseline = json.loads(baseline_path.read_text())
    baseline_archive = HERE / "artifacts" / "v1-weighted-kernel.tar.gz"
    candidate_archive = HERE / "artifacts" / "v2-weighted-probe-source.tar.gz"
    files = [HERE/'solver.c', HERE/'engine.py', HERE/'development_probe.py',
             ROOT/'experiments/frequency_shift/solver.c', ROOT/'experiments/frequency_shift/engine.py',
             ROOT/'experiments/frequency_native/engine.py', ROOT/'experiments/frequency_cost259/weighted.py',
             ROOT/'experiments/frequency_cost259/sources.py', ROOT/'experiments/frequency_cost259/benchmark.py',
             weighted.MANIFEST, weighted.HERE/'sources.json', HERE/'test_engine.py', baseline_path,
             baseline_archive, candidate_archive]
    pins = {str(p.relative_to(ROOT)):sha256(p.read_bytes()).hexdigest() for p in files}
    changed = {"experiments/frequency_weighted/solver.c", "experiments/frequency_weighted/development_probe.py"}
    for path, expected in baseline["sources"].items():
        if path not in changed and pins[path] != expected:
            raise ValueError(f"Unmatched baseline dependency {path}")
    binary = Path(engine.prepare())
    rows = []
    for case, oracle in weighted.build_cases(split='development'):
        plans = []
        began = monotonic_ns()
        status = engine.solve(weighted.solver_input(case), began+10_000_000_000, plans.append)
        solve_end = monotonic_ns()-began
        score = raw = None
        if plans:
            if len(plans) != 1:
                raise ValueError('Unexpected number of plans')
            score = weighted.check(case, plans[0])
            raw, original = oracle.source_costs(plans[0])
            if score != original or oracle.verify(plans[0]) != score:
                raise ValueError('Original and normalized objectives disagree')
        returned = monotonic_ns()-began
        payload = json.dumps(weighted.solver_input(case), sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode()
        rows.append({'id':case['id'], 'status':status, 'budget_ns':10_000_000_000,
                     'payload_sha256':sha256(payload).hexdigest(), 'payload_bytes':len(payload),
                     'solve_return_ns':solve_end, 'verified_return_ns':returned,
                     'score':score, 'raw_units':raw, 'raw_scale':oracle.raw_scale,
                     'filtered_scale':oracle.scale, 'quality_budget':case['budget'],
                     'on_time_verified':score is not None and returned<=10_000_000_000,
                     'metrics':engine.last_metrics()})
        print(case['id'], status, 'decisions',rows[-1]['metrics']['decisions'], flush=True)
    if any(sha256((ROOT/p).read_bytes()).hexdigest()!=v for p,v in pins.items()):
        raise ValueError('Diagnostic source changed')
    report = {'scope':'in-process native diagnostic on previously designated Siemens development only; no control or latency qualification',
              'sources':pins, 'binary_sha256':sha256(binary.read_bytes()).hexdigest(), 'rows':rows}
    previous = baseline["rows"]
    matched_fields = ("id", "budget_ns", "quality_budget", "raw_scale", "filtered_scale")
    if len(rows) != 4 or len(previous) != 4 or any(
        old[key] != new[key] for old,new in zip(previous,rows) for key in matched_fields
    ):
        raise ValueError("Different case IDs, budget, or thresholds across versions")
    report["comparison"] = {
        "basis": "Four identical development cases and 10-second budgets, one sequential diagnostic observation per binary. Decision counts and arc revisions describe different searches.",
        "v1": {"commit": "810cf4d5c63be3d062723555d0b8bd2c4797577b",
               "verified_on_time": sum(row["on_time_verified"] for row in previous),
               "unknown": sum(row["status"]=="UNKNOWN" for row in previous),
               "denominator": len(previous)},
        "v2": {"verified_on_time": sum(row["on_time_verified"] for row in rows),
               "unknown": sum(row["status"]=="UNKNOWN" for row in rows),
               "denominator": len(rows)}
    }
    with output.open("x") as target:
        json.dump(report,target,indent=2,sort_keys=True)
        target.write("\n")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    run(parser.parse_args().output)
