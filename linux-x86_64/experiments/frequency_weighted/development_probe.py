"""Diagnostic in-process native calls on development inputs; not a service comparison."""
import json
from hashlib import sha256
from pathlib import Path
from time import monotonic_ns

from experiments.frequency_cost259 import weighted
from . import engine

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def run():
    files = [HERE/'solver.c', HERE/'engine.py', HERE/'development_probe.py',
             ROOT/'experiments/frequency_shift/solver.c', ROOT/'experiments/frequency_shift/engine.py',
             ROOT/'experiments/frequency_native/engine.py', ROOT/'experiments/frequency_cost259/weighted.py',
             ROOT/'experiments/frequency_cost259/sources.py', ROOT/'experiments/frequency_cost259/benchmark.py',
             weighted.MANIFEST, weighted.HERE/'sources.json']
    pins = {str(p.relative_to(ROOT)):sha256(p.read_bytes()).hexdigest() for p in files}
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
        rows.append({'id':case['id'], 'status':status, 'budget_ns':10_000_000_000,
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
    out = HERE/'development-probe-v1.json'
    if out.exists():
        raise FileExistsError(out)
    out.write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')


if __name__ == '__main__':
    run()
