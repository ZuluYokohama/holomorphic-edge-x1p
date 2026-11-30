"""Engineering comparison on all 15 previously opened historical UHF states."""
import argparse
import json
import math
from pathlib import Path
import random
import statistics
import time

from experiments.frequency_repack_historical import benchmark
from . import propagation, reduced_sat, study


PROTOCOL = study.HERE / "protocol-reduced-sat-open15.json"
SPEC = json.loads(PROTOCOL.read_bytes())
BUDGET = SPEC["deadline_ns"]
METHODS = tuple(SPEC["methods"])
SEEDS = tuple(SPEC["seeds"])


def timed(service, case, oracle):
    began = time.monotonic_ns()
    row, done = service.trial(case, oracle, BUDGET, began)
    row["returned_ns"] = time.monotonic_ns() - began
    row["worker_restarted"], row["cleanup_ns"] = service.rearm(row, done)
    return row


def setup_sources():
    pins = study.sources(PROTOCOL, benchmark, reduced_sat.__name__)
    previous = study.HERE / "runs/historical-confirmation-v1/setup.json"
    previous_sources = json.loads(previous.read_bytes())["sources"]
    for name, expected in previous_sources.items():
        if study.digest((study.ROOT / name).read_bytes()) != expected:
            raise ValueError(f"Published historical source changed: {name}")
    pins.update(previous_sources)
    pins[str(Path(__file__).resolve().relative_to(study.ROOT))] = study.digest(Path(__file__).read_bytes())
    return pins


def schedule(cases, run):
    keys = sorted(cases)
    random.Random(SEEDS[run]).shuffle(keys)
    order = []
    for i, key in enumerate(keys):
        start = i % len(METHODS)
        methods = METHODS[start:] + METHODS[:start]
        order.extend((key, method) for method in (methods[::-1] if run else methods))
    return order


def run_once(cases, run):
    services = {}
    warm = {"id":"warm", "stations":[100,101], "prior":[54,55], "max_retunes":2,
            "domains":[[14,15],[14,15]], "forbidden":[[0,14,1,14]]}
    class WarmOracle:
        def verify(self, plan):
            return benchmark.check(warm, plan)
    try:
        for method in METHODS:
            candidates = {"reduced_sat": reduced_sat, "propagation": propagation}
            arm = "repair" if method in candidates else method
            module = candidates.get(method, reduced_sat)
            services[method] = study.Service(arm, benchmark, module.__name__)
            if not study.timely(timed(services[method], warm, WarmOracle())):
                raise RuntimeError("Backend warm-up failed")
        rows = []
        for key, method in schedule(cases, run):
            row = timed(services[method], *cases[key])
            row["arm"] = method
            rows.append(row)
        return rows, {m: s.startup_ns for m, s in services.items()}
    finally:
        for service in services.values():
            service.close()


def metrics(rows):
    result = {}
    for m in METHODS:
        selected = [r for r in rows if r["arm"] == m]
        pos = [r for r in selected if r["case_id"].endswith("-e0")]
        durations = sorted(r["returned_ns"] if study.timely(r) else BUDGET for r in pos)
        result[m] = {"positives": len(pos), "timely": sum(study.timely(r) for r in pos),
                     "p95_ns": durations[math.ceil(0.95*len(pos))-1],
                     "median_ns": statistics.median(durations),
                     "invalid": sum(r["invalid"] is not None for r in selected),
                     "errors": sum(r["error"] is not None for r in selected),
                     "positive_infeasibility_reports": sum(r["service_status"] == "INFEASIBLE" for r in pos),
                     "negative_infeasibility_reports": sum(r["service_status"] == "INFEASIBLE" for r in selected if r["case_id"].endswith("-e3")),
                     "negative_proposals": sum(r["plan"] is not None for r in selected if r["case_id"].endswith("-e3"))}
    return result


def reduction(case):
    payload = benchmark.solver_input(case)
    start = time.monotonic_ns()
    status, request, active, fixed = reduced_sat.presolve(payload, start+BUDGET)
    elapsed = time.monotonic_ns() - start
    row = {"status": status, "stations": len(case["domains"]), "domain_values": sum(map(len, case["domains"])),
           "pairs": len(case["forbidden"]), "cap": case["max_retunes"], "residual": None}
    if request is not None:
        row["residual"] = {"stations": len(active), "domain_values": sum(map(len,request["domains"])),
                           "pairs": len(request["forbidden"]), "cap": request["max_retunes"],
                           "sha256": study.digest(study.canonical([request, active, fixed]))}
    return row, elapsed


def check(data, cases):
    if data["sources"] != setup_sources() or data["data_pins"] != study.data_pins(benchmark):
        raise ValueError("Source or FCC pins differ")
    if len(data["runs"]) != len(SEEDS) or len(cases) != 30:
        raise ValueError("Incomplete diagnostic grid")
    if data["verdict"] != SPEC["verdict"] or tuple(data["seeds"]) != SEEDS or data["budget_ns"] != BUDGET:
        raise ValueError("Incorrect engineering protocol")
    if set(data["presolve_only"]) != set(cases):
        raise ValueError("Incomplete presolve ablation")
    for key, entry in data["presolve_only"].items():
        expected, _ = reduction(cases[key][0])
        if expected != entry["reduction"] or not 0 < entry["elapsed_ns"] < BUDGET:
            raise ValueError("Presolve ablation differs")
    for i, experiment in enumerate(data["runs"]):
        for row, (key, arm) in zip(experiment["rows"], schedule(cases,i), strict=True):
            case, oracle = cases[key]
            if (row["case_id"], row["arm"]) != (key, arm) or row["budget_ns"] != BUDGET:
                raise ValueError("Planned case, arm or budget changed")
            if row["payload_sha256"] != study.digest(study.canonical(benchmark.solver_input(case))):
                raise ValueError("Incorrect worker payload")
            if row["plan"] is not None:
                if row["retunes"] != study.verify_plan(case, oracle, row["plan"], benchmark):
                    raise ValueError("Cost mismatch")
                if not 0 <= row["request_sent_ns"] <= row["verified_ns"] <= min(row["returned_ns"], BUDGET):
                    raise ValueError("Invalid solver timestamps")
        if experiment["summary"] != metrics(experiment["rows"]):
            raise ValueError("Changed diagnostic summary")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run","replay"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "run" and args.out.exists():
        raise FileExistsError(args.out)
    cases = {case["id"]: (case, oracle) for split in ("development","confirmation")
             for case, oracle in benchmark.build_cases(benchmark.DEFAULT_CACHE, split)}
    if args.action == "run":
        data = {"verdict": SPEC["verdict"],
                "sources": setup_sources(), "data_pins": study.data_pins(benchmark), "dependencies": study.dependencies(),
                "seeds": SEEDS, "budget_ns": BUDGET, "runs": []}
        for i in range(len(SEEDS)):
            rows, startup = run_once(cases, i)
            data["runs"].append({"rows": rows, "startup_ns": startup, "summary": metrics(rows)})
        data["presolve_only"] = {}
        for key, (case, _) in sorted(cases.items()):
            stats, elapsed = reduction(case)
            data["presolve_only"][key] = {"reduction": stats, "elapsed_ns": elapsed}
        check(data, cases)
        args.out.parent.mkdir(exist_ok=True, parents=True)
        with args.out.open("xb") as file:
            file.write(study.canonical(data))
    else:
        data = json.loads(args.out.read_bytes())
        check(data, cases)
    print(json.dumps([r["summary"] for r in data["runs"]], sort_keys=True))
    print(study.digest(args.out.read_bytes()))


if __name__ == "__main__":
    main()
