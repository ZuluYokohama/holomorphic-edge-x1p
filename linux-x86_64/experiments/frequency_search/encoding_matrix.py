"""Compare four installed native SAT engines and two cardinality factors on exposed FCC requests."""
import argparse
from collections import Counter
import itertools
import json
import os
from pathlib import Path
import random
from statistics import median
from tempfile import TemporaryDirectory
import threading
import time
from unittest.mock import patch

from experiments.frequency_repack import controls
from experiments.frequency_repack_historical import benchmark
from . import study

MODULE = "experiments.frequency_search.encoding_matrix"
ENGINES = ("g4", "cadical195", "cadical153", "m22")
BASE = "g4/seq/seq"
SEEDS = (20261130, 20261201)
BUDGET = 2_000_000_000
VERDICT = "engineering only, previously exposed FCC states"
TEXAS = "confirmation-r00-e0"


def encode(case, amo, cap):
    """Follow the published SAT control's literal order, variable numbering and clause order."""
    from pysat.card import CardEnc, EncType
    types = {"seq": EncType.seqcounter, "pair": EncType.pairwise, "total": EncType.totalizer}
    domains, prior = case["domains"], case["prior"]
    if any(not row for row in domains):
        return None
    var, top, clauses, kept = {}, 0, [], []
    for i, row in enumerate(domains):
        for c in row:
            top += 1
            var[i, c] = top
        literals = [var[i, c] for c in row]
        clauses.append(literals)
        if len(literals) > 1:
            enc = CardEnc.atmost(literals, bound=1, top_id=top, encoding=types[amo])
            clauses.extend(enc.clauses)
            top = max(top, enc.nv)
        if prior[i] in row:
            kept.append(var[i, prior[i]])
    allowed = case["max_retunes"] - (len(domains)-len(kept))
    if allowed < 0:
        return None
    if allowed < len(kept):
        enc = CardEnc.atmost([-k for k in kept], bound=allowed, top_id=top, encoding=types[cap])
        clauses.extend(enc.clauses)
    clauses.extend([-var[u,a],-var[v,b]] for u,a,v,b in case["forbidden"])
    return clauses, kept, var


def solve(case, deadline_ns, publish):
    """Loaded in the study's usual spawned worker. Keep all diagnostic output on a side file."""
    from pysat.solvers import Solver
    method = os.environ["FCC_MATRIX_METHOD"]
    engine, amo, cap = method.split("/")
    begin = time.monotonic_ns()
    encoded = encode(case, amo, cap)
    stats = {"id":case["id"], "encoding_ns":time.monotonic_ns()-begin, "clauses":0}
    try:
        if encoded is None:
            return "INFEASIBLE"
        clauses, kept, var = encoded
        stats["clauses"] = len(clauses)
        with Solver(name=engine, bootstrap_with=clauses) as sat:
            stats["variables"] = sat.nof_vars()
            sat.set_phases(kept)
            remaining = (deadline_ns-time.monotonic_ns())/1e9
            if remaining <= 0:
                return "UNKNOWN"
            timer = None
            if engine in ("g4", "m22"):
                timer = threading.Timer(remaining,sat.interrupt)
                timer.daemon = True
                timer.start()
            try:
                began_search = time.monotonic_ns()
                result = sat.solve_limited(expect_interrupt=True)
                stats["search_ns"] = time.monotonic_ns()-began_search
                if result is True:
                    positive = {x for x in sat.get_model() if x > 0}
                    publish([next(c for c in ds if var[i,c] in positive) for i,ds in enumerate(case["domains"])])
                    return "FEASIBLE"
                return "INFEASIBLE" if result is False else "UNKNOWN"
            finally:
                stats["work"] = sat.accum_stats()
                if timer is not None:
                    timer.cancel()
                    timer.join()
    finally:
        # The usual publish callback already sent any plan to the caller.
        with open(os.environ["FCC_MATRIX_TRACE"],"a") as f:
            f.write(json.dumps(stats,separators=(",",":"))+"\n")


def original_clauses(case):
    """Capture the actual unmodified control's native input without invoking search."""
    class Captured(Exception):
        pass

    def capture(bootstrap_with):
        raise Captured(bootstrap_with)
    with patch("pysat.solvers.Glucose4",capture):
        try:
            status = controls.sat_pb(case,time.monotonic_ns()+BUDGET,None)
        except Captured as got:
            return got.args[0]
    if status != "INFEASIBLE":
        raise ValueError(f"Unexpected original control status {status}")
    return None


def check_tiny():
    from pysat.solvers import Solver
    rng = random.Random(293403)
    tally = Counter()
    for i in range(64):
        n = rng.randint(1,4)
        domains = [rng.sample(range(3),rng.randint(1,3)) for _ in range(n)]
        pairs = []
        for _ in range(rng.randrange(9)):
            u,v = rng.randrange(n),rng.randrange(n)
            pairs.append([u,rng.choice(domains[u]),v,rng.choice(domains[v])])
        case = {"domains":domains, "prior":[rng.randrange(3) for _ in range(n)], "forbidden":pairs}
        for limit in range(n+1):
            case["max_retunes"] = limit
            tally["case_caps"] += 1
            for amo,cap in itertools.product(("seq","pair"),("seq","total")):
                encoded = encode(case,amo,cap)
                if (amo,cap) == ("seq","seq"):
                    assert (None if encoded is None else encoded[0]) == original_clauses(case)
                with Solver(name=ENGINES[i % len(ENGINES)],bootstrap_with=encoded[0] if encoded else []) as sat:
                    for plan in itertools.product(*case["domains"]):
                        truth = (sum(a!=b for a,b in zip(plan,case["prior"]))<=limit
                                 and not any(plan[u]==a and plan[v]==b for u,a,v,b in case["forbidden"]))
                        result = encoded is not None and sat.solve(assumptions=[encoded[2][j,c] for j,c in enumerate(plan)])
                        if result != truth:
                            raise AssertionError((case,amo,cap,plan,truth))
                        tally["projected_assignments"] += 1
    return dict(tally)


class MatrixService(study.Service):
    def __init__(self,method,path):
        self.method = method
        self.tracepath = path
        path.touch()
        super().__init__("repair",benchmark,MODULE)

    def start(self):
        with patch.dict(os.environ,{"FCC_MATRIX_METHOD":self.method,"FCC_MATRIX_TRACE":str(self.tracepath)}):
            return super().start()


def timed(service,case,oracle,trace):
    began = time.monotonic_ns()
    row, done = service.trial(case,oracle,BUDGET,began)
    row["returned_ns"] = time.monotonic_ns()-began
    row["worker_restarted"],row["cleanup_ns"] = service.rearm(row,done)
    line = trace.readline()
    row["native"] = json.loads(line) if line else None
    if line and row["native"]["id"] != benchmark.solver_input(case)["id"]:
        raise ValueError("Native telemetry belongs to a different case")
    row["arm"] = service.method
    return row


def schedule(keys,methods,seed):
    rng = random.Random(seed)
    keys = list(sorted(keys))
    rng.shuffle(keys)
    planned = []
    for key in keys:
        order = list(methods)
        rng.shuffle(order)
        planned.extend((key,m) for m in order)
    return planned


def stage(cases, methods, seeds):
    warm = {"id":"warm","stations":[2,3],"prior":[30,30],"domains":[[14,15],[14,15]],
            "forbidden":[[0,14,1,14]],"max_retunes":2}
    class WarmOracle:
        def verify(self,plan):
            return benchmark.check(warm,plan)
    runs = []
    for seed in seeds:
        services, files = {}, {}
        with TemporaryDirectory() as tmp:
            try:
                for i,method in enumerate(methods):
                    path = Path(tmp)/f"trace-{i}"
                    services[method] = MatrixService(method,path)
                    files[method] = path.open()
                    if not study.timely(timed(services[method],warm,WarmOracle(),files[method])):
                        raise RuntimeError(f"Warm-up failed: {method}")
                runs.append([timed(services[m],*cases[k],files[m]) for k,m in schedule(cases,methods,seed)])
            finally:
                for s in services.values():
                    s.close()
                for f in files.values():
                    f.close()
    return runs


def ranked(runs,cap):
    rows = [r for run in runs for r in run]
    candidates = {}
    for method in {r["arm"] for r in rows}:
        mine = [r for r in rows if r["arm"]==method]
        if all(study.timely(r) and r["retunes"]<=cap for r in mine):
            candidates[method] = median(r["returned_ns"] for r in mine)
    return sorted(candidates,key=lambda m:(candidates[m],m))


def source_pins():
    old = study.HERE/"runs/historical-confirmation-v1/setup.json"
    pins = dict(json.loads(old.read_bytes())["sources"])
    pins[str(old.relative_to(study.ROOT))] = study.digest(old.read_bytes())
    here = Path(__file__).resolve()
    pins[str(here.relative_to(study.ROOT))] = study.digest(here.read_bytes())
    for name,expected in pins.items():
        if study.digest((study.ROOT/name).read_bytes())!=expected:
            raise ValueError(f"Source changed: {name}")
    return pins


def inventory(cases, methods):
    digests = {}
    for k,(case,_) in cases.items():
        digests[k] = {}
        for amo,cap in sorted({tuple(m.split("/")[1:]) for m in methods}):
            enc = encode(case,amo,cap)
            clauses = None if enc is None else enc[0]
            if (amo,cap)==("seq","seq") and original_clauses(case)!=clauses:
                raise ValueError("Sequential clauses differ from original SAT/PB control")
            digests[k][f"{amo}/{cap}"] = study.digest(study.canonical(clauses))
    return digests


def check_rows(runs,cases,methods,seeds):
    for rows,seed in zip(runs,seeds,strict=True):
        for row,(key,method) in zip(rows,schedule(cases,methods,seed),strict=True):
            if (row["arm"],row["case_id"])!=(method,key) or row["budget_ns"]!=BUDGET:
                raise ValueError("Diagnostic schedule changed")
            case,oracle = cases[key]
            if row["payload_sha256"]!=study.digest(study.canonical(benchmark.solver_input(case))):
                raise ValueError("Request bytes changed")
            if row["plan"] is not None:
                if study.verify_plan(case,oracle,row["plan"],benchmark)!=row["retunes"]:
                    raise ValueError("Independent cost changed")
                if not (0<=row["request_sent_ns"]<=row["verified_ns"]<=min(BUDGET,row["returned_ns"])):
                    raise ValueError("Time ordering invalid")
                if row["native"] is None or not row["native"].get("work"):
                    raise ValueError("Missing native counters")


def selections(engine_runs, encoding_runs=None):
    cap = max(r["retunes"] for rows in engine_runs for r in rows if r["arm"]==BASE and study.timely(r))
    engine_winner = ranked(engine_runs,cap)[0]
    engine = engine_winner.split("/")[0]
    encodings = [engine_winner,f"{engine}/pair/seq",f"{engine}/seq/total",f"{engine}/pair/total"]
    if encoding_runs is None:
        return encodings, None
    # Pick the best different setup within the winning engine; retain the engine-only
    # winner in the full cohort even if a new encoding takes first place.
    winners = ranked(encoding_runs,cap)
    selected = list(dict.fromkeys((BASE,engine_winner,winners[0])))
    if len(selected)==1:
        selected.extend(winners[1:2])
    return encodings,selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("test","run","replay"))
    parser.add_argument("--out",type=Path)
    args = parser.parse_args()
    if args.action=="test":
        print(check_tiny())
        return
    if args.out is None or (args.action=="run" and args.out.exists()):
        parser.error("Use a new --out for run or an existing receipt for replay")
    cases = {case["id"]:(case,oracle) for split in ("development","confirmation")
             for case,oracle in benchmark.build_cases(benchmark.DEFAULT_CACHE,split)}
    texas = {TEXAS:cases[TEXAS]}
    engines = [f"{e}/seq/seq" for e in ENGINES]
    screen = (*SEEDS,20261202)
    if args.action=="run":
        data = {"verdict":VERDICT,"sources":source_pins(),"data_pins":study.data_pins(benchmark),
                "dependencies":study.dependencies(),"self_test":check_tiny()}
        data["engine_runs"] = stage(texas,engines,screen)
        encodings,_ = selections(data["engine_runs"])
        data["encoding_runs"] = stage(texas,encodings,screen)
        _,chosen = selections(data["engine_runs"],data["encoding_runs"])
        data["cohort_runs"] = stage(cases,chosen,SEEDS)
        data["cnf_sha256"] = inventory(cases,[*engines,*encodings])
    else:
        data = json.loads(args.out.read_bytes())
    if data["verdict"]!=VERDICT or data["sources"]!=source_pins() or data["data_pins"]!=study.data_pins(benchmark):
        raise ValueError("Engineering receipt identity differs")
    encodings,chosen = selections(data["engine_runs"],data["encoding_runs"])
    check_rows(data["engine_runs"],texas,engines,screen)
    check_rows(data["encoding_runs"],texas,encodings,screen)
    check_rows(data["cohort_runs"],cases,chosen,SEEDS)
    if args.action=="replay" and data["cnf_sha256"]!=inventory(cases,[*engines,*encodings]):
        raise ValueError("CNF changed")
    if args.action=="run":
        with args.out.open("xb") as f:
            f.write(study.canonical(data))
    print(json.dumps({"encodings":encodings,"cohort":chosen,"sha256":study.digest(args.out.read_bytes())}))


if __name__=="__main__":
    main()
