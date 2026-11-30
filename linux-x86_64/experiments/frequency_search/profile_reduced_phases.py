"""Attribute warm, exposed-state latency and Texas CDCL work for the two SAT/PB variants."""
import argparse
import json
from pathlib import Path
import time
from unittest.mock import patch

from experiments.frequency_repack import controls
from experiments.frequency_repack_historical import benchmark
from . import compare_reduced_sat as comparison
from . import reduced_sat, study

METHODS = ("sat_pb", "reduced_sat")
clock = time.monotonic_ns


def caller_trial(service, case, oracle):
    stamps = {}
    normalized = benchmark.check
    verify = oracle.verify

    def check(request, plan):
        stamps["decoded_candidate_ns"] = clock() - begin
        cost = normalized(request, plan)
        stamps["normalized_end_ns"] = clock() - begin
        return cost

    def original(plan):
        cost = verify(plan)
        stamps["source_end_ns"] = clock() - begin
        return cost

    with patch.object(benchmark, "check", check), patch.object(oracle, "verify", original):
        begin = clock()
        row, done = service.trial(case, oracle, comparison.BUDGET, begin)
        row["returned_ns"] = clock() - begin
    row["worker_restarted"], row["cleanup_ns"] = service.rearm(row, done)
    row.update(stamps)
    return row


def caller_pass(cases, run):
    services = {}
    warm = {"id":"warm", "stations":[100,101], "prior":[54,55], "max_retunes":2,
            "domains":[[14,15],[14,15]], "forbidden":[[0,14,1,14]]}
    class WarmOracle:
        def verify(self, plan):
            return benchmark.check(warm, plan)
    try:
        for name in METHODS:
            service = study.Service("repair" if name == "reduced_sat" else name, benchmark, reduced_sat.__name__)
            services[name] = service
            if not study.timely(comparison.timed(service, warm, WarmOracle())):
                raise RuntimeError("Warm-up failed")
        rows = []
        for key, name in comparison.schedule(cases, run):
            if name in METHODS:
                row = caller_trial(services[name], *cases[key])
                row["arm"] = name
                rows.append(row)
        return rows
    finally:
        for service in services.values():
            service.close()


def native_trial(case, oracle, name):
    from pysat import solvers
    payload = benchmark.solver_input(case)
    stamps = {}
    presolve_impl = reduced_sat.presolve

    def presolve(*args):
        t = clock()
        reduced = presolve_impl(*args)
        stamps["presolve_ns"] = clock() - t
        return reduced

    class ObservedGlucose(solvers.Glucose4):
        def __init__(self, bootstrap_with, **kwargs):
            stamps["cnf_ready_ns"] = clock() - start
            stamps["input_clauses"] = len(bootstrap_with)
            super().__init__(bootstrap_with=bootstrap_with, **kwargs)
            stamps["native_ready_ns"] = clock() - start
            stamps["native_variables"] = self.nof_vars()

        def solve_limited(self, **kwargs):
            stamps["search_start_ns"] = clock() - start
            result = super().solve_limited(**kwargs)
            stamps["search_end_ns"] = clock() - start
            stamps["native_counters"] = self.accum_stats()
            return result

    plans = []
    with patch.object(solvers, "Glucose4", ObservedGlucose), patch.object(reduced_sat, "presolve", presolve):
        start = clock()
        method = controls.sat_pb if name == "sat_pb" else reduced_sat.solve
        stamps["status"] = method(payload, start + comparison.BUDGET, plans.append)
        stamps["return_ns"] = clock() - start
    stamps.update(arm=name, plan=plans[0], retunes=study.verify_plan(case, oracle, plans[0], benchmark))
    return stamps


def check(data, cases):
    if data["verdict"] != comparison.SPEC["verdict"] or data["sources"] != sources() or data["data_pins"] != study.data_pins(benchmark):
        raise ValueError("Phase profile identity changed")
    if len(data["caller_runs"]) != 2 or len(data["texas_native_runs"]) != 2:
        raise ValueError("Incomplete phase grid")
    for i, rows in enumerate(data["caller_runs"]):
        order = [(k,m) for k,m in comparison.schedule(cases, i) if m in METHODS]
        for row, (key, method) in zip(rows,order,strict=True):
            if (row["case_id"], row["arm"]) != (key,method):
                raise ValueError("Unexpected schedule")
            case, oracle = cases[key]
            verified = study.verify_plan(case, oracle, row["plan"], benchmark)
            if row["retunes"] != verified or not study.timely(row):
                raise ValueError("Source verification or timing changed")
            stamps = [row[k] for k in ("request_sent_ns","decoded_candidate_ns","normalized_end_ns","source_end_ns","verified_ns","returned_ns")]
            if stamps != sorted(stamps):
                raise ValueError("Phase ordering differs")
    case, oracle = cases["confirmation-r00-e0"]
    for i, rows in enumerate(data["texas_native_runs"]):
        correct_order = METHODS if i == 0 else METHODS[::-1]
        for row, arm in zip(rows, correct_order, strict=True):
            if row["arm"] != arm or row["retunes"] != study.verify_plan(case,oracle,row["plan"],benchmark):
                raise ValueError("Native plan or arm differs")
            ns = [row[k] for k in ("cnf_ready_ns","native_ready_ns","search_start_ns","search_end_ns","return_ns")]
            if ns != sorted(ns) or not row["native_counters"] or not row["input_clauses"]:
                raise ValueError("Native profile invalid")


def sources():
    current = Path(__file__).resolve()
    return {**comparison.setup_sources(),str(current.relative_to(study.ROOT)):study.digest(current.read_bytes())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("run","replay"))
    parser.add_argument("--out",type=Path,required=True)
    args = parser.parse_args()
    if args.action == "run" and args.out.exists():
        raise FileExistsError(args.out)
    cases = {c["id"]:(c,o) for split in ("development","confirmation")
             for c,o in benchmark.build_cases(benchmark.DEFAULT_CACHE,split) if c["id"].endswith("-e0")}
    if args.action == "run":
        calls = [caller_pass(cases,i) for i in range(2)]
        controls.preload("sat_pb")
        texas = cases["confirmation-r00-e0"]
        native = [[native_trial(*texas,m) for m in order] for order in (METHODS,METHODS[::-1])]
        data = {"verdict":comparison.SPEC["verdict"],"sources":sources(),"data_pins":study.data_pins(benchmark),
                "caller_runs":calls,"texas_native_runs":native}
        check(data,cases)
        with args.out.open("xb") as file:
            file.write(study.canonical(data))
    else:
        data = json.loads(args.out.read_bytes())
        check(data,cases)
    print(study.digest(args.out.read_bytes()))


if __name__ == "__main__":
    main()
