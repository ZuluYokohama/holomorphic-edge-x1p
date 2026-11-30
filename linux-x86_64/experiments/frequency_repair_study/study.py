"""Four-arm caller-timed evaluation with independent source checks and owner-only witnesses."""
import argparse
import json
import multiprocessing as mp
import os
from pathlib import Path
import platform
import random
import subprocess
from time import monotonic_ns as clock

from experiments.frequency_weighted_study import study as weighted
from experiments.frequency_weighted_study.study import (
    base, canonical, catalog, compare_plan, data, digest, metrics, model, read, shared,
    synthetic, verdict, write,
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PROTOCOL = HERE / "protocol.json"
ARMS = ("repair", "weighted", "cp_sat", "choco")
FIELDS = frozenset(model.FIELDS)
NATIVE = frozenset(("repair", "weighted"))
REPAIR_COUNTERS = frozenset(("seed_complete", "moves", "uphill_moves", "improvements",
                             "candidate_checks", "initial_cost_lo", "initial_cost_hi",
                             "best_cost_lo", "best_cost_hi"))


def sources():
    pins = weighted.sources()
    packages = {
        "frequency_repair": ("__init__.py", "engine.py", "solver.c", "test_engine.py", "test_deltas.c"),
        "frequency_repair_study": ("__init__.py", "study.py", "test_study.py", "protocol.json"),
    }
    for package, filenames in packages.items():
        for filename in filenames:
            path = Path("experiments", package, filename)
            pins[path.as_posix()] = digest((ROOT / path).read_bytes())
    return dict(sorted(pins.items()))


def worker(arm, pipe):
    if arm != "repair":
        return weighted.worker(arm, pipe)
    from experiments.frequency_repair import engine
    try:
        started = clock()
        lib = Path(engine.prepare())
        build = {"binary_sha256": digest(lib.read_bytes()), "flags": list(engine.FLAGS)}
        pipe.send_bytes(canonical({"kind": "ready", "init_ns": clock()-started, "build": build, "jvm": None}))
    except Exception as error:
        pipe.send_bytes(canonical({"kind": "error", "error_type": type(error).__name__}))
        return
    while True:
        try:
            request = json.loads(pipe.recv_bytes())
        except EOFError:
            return
        if request is None:
            return

        def publish(plan):
            pipe.send_bytes(canonical({"kind": "candidate", "plan": plan}))
            raise base.Published

        try:
            if set(request["case"]) != FIELDS:
                raise ValueError("Unexpected solver fields")
            status = engine.solve(request["case"], request["deadline_ns"], publish)
        except base.Published:
            status = "PROPOSED"
        except Exception as error:
            status = "ERROR"
            pipe.send_bytes(canonical({"kind": "error", "error_type": type(error).__name__}))
        pipe.send_bytes(canonical({"kind": "done", "status": status, "metrics": engine.last_metrics(), "healthy": True}))


def public_row(row):
    arm = row["arm"]
    if arm not in ARMS:
        raise ValueError("Unexpected arm")
    stats = row["native_metrics"]
    if stats is not None:
        if arm not in NATIVE or any(type(x) is not int or not 0 <= x < 2**64 for x in stats.values()):
            raise ValueError("Unexpected control or unbounded native telemetry")
    if arm != "repair":
        weighted.public_row(row)
        return
    weighted.public_row({**row, "native_metrics": None})
    if stats is not None:
        if not REPAIR_COUNTERS.issubset(stats) or stats["seed_complete"] not in (0, 1):
            raise ValueError("Invalid repair counters")
        common = {k:v for k,v in stats.items() if k not in REPAIR_COUNTERS}
        base.public_row({**{k:v for k,v in row.items() if k != "raw_score"}, "native_metrics": common})


def validate_row(row, case, oracle, private, budget):
    public_row(row)
    if row["arm"] != "repair":
        weighted.validate_row(row, case, oracle, private, budget)
        return
    weighted.validate_row({**row, "native_metrics": None}, case, oracle, private, budget)
    m = row["native_metrics"]
    if m is None and row["status"] in ("INTERRUPTED", "ERROR", "DELIVERY_TIMEOUT"):
        return
    if (not m or m["workspace_limit_bytes"] != 64 * 1024**2
            or m["arena_used_bytes"] > m["arena_limit_bytes"]
            or m["arena_limit_bytes"] + m["ffi_buffer_bytes"] > m["workspace_limit_bytes"]):
        raise ValueError("Repair solver exceeded its native and FFI workspace limit")


class Service(weighted.Service):
    def start(self):
        context = mp.get_context("spawn")
        started = clock()
        self.pipe,child = context.Pipe()
        self.wire = base.Wire(self.pipe)
        self.process = context.Process(target=worker,args=(self.arm,child))
        self.process.start()
        child.close()
        try:
            ready = self.wire.receive(started+180_000_000_000)
            if not ready or ready["kind"]!="ready":
                raise RuntimeError(f"{self.arm} failed to initialize")
            if self.arm=="choco":
                self.jvm_fd=os.pidfd_open(ready["jvm"]["pid"])
            ready["cold_ready_ns"] = clock()-started
            case,oracle = synthetic()
            began = clock()
            reply = self.trial(case,oracle,2_000_000_000,began)
            row = reply.row
            row["returned_ns"] = clock()-began
            if not self.drain(reply) or not base.timely(row) or row["score"]!=4 or row["raw_score"]!=43:
                raise RuntimeError(f"{self.arm} failed the independently verified positive-cost warmup")
            ready.update(warmup_score=row["score"],warmup_raw_score=row["raw_score"],warmup_ns=row["returned_ns"],
                         warmup_witness_sha256=row["witness_sha256"],warmup_payload_sha256=row["payload_sha256"],
                         caller_ready_ns=clock()-started)
            self.starts.append(ready)
        except BaseException:
            self.close()
            raise

    def settle(self,reply,private):
        began = clock()
        healthy = self.drain(reply)
        row = reply.row
        row["worker_restarted"]=not healthy
        if not healthy:
            self.close()
            self.start()
        reported = {v for v in (row["invalid_sha256"],row["witness_sha256"]) if v is not None}
        reported.update(x["witness_sha256"] for x in row["late"])
        if {private.save(p) for p in reply.plans}!=reported:
            raise ValueError("Private witness inventory changed")
        row["cleanup_ns"]=clock()-began
        public_row(row)


def order(keys,seed,reverse):
    keys=sorted(keys)
    random.Random(seed).shuffle(keys)
    tasks=[]
    for i,k in enumerate(keys):
        arms=ARMS[i%len(ARMS):]+ARMS[:i%len(ARMS)]
        tasks.extend([k,a] for a in (arms[::-1] if reverse else arms))
    return tasks


def comparison(rows):
    by={a:metrics([r for r in rows if r["arm"]==a]) for a in ARMS}
    fastest=min(by[a]["p95_ns"] for a in ARMS[1:])
    clean=all(not any(m[k] for k in ("invalid","errors","false_infeasible")) for m in by.values())
    full=by[ARMS[0]]["verified"]==by[ARMS[0]]["requests"]
    passed=clean and full and 4*by[ARMS[0]]["p95_ns"]<=3*fastest and by[ARMS[0]]["p95_ns"]<fastest
    censored=all(by[a]["p95_censored"] for a in ARMS[1:])
    return {"arms":by,"clean":clean,"full_candidate_coverage":full,"fastest_controls":[a for a in ARMS[1:] if by[a]["p95_ns"]==fastest],
            "all_baseline_p95_censored":censored,"gate":passed,
            "comparison":"failed" if not passed else ("censored_lower_bound" if censored else "observed_comparative")}


def summary(rows,ready,cat,split,spec):
    result=comparison(rows)
    grouped={g:comparison([r for r in rows if cat[r["case_id"]]["group"]==g]) for g in sorted({c["group"] for c in cat.values()})}
    result["networks"]=grouped
    result["requests"]={k:comparison([r for r in rows if r["case_id"]==k]) for k in sorted(cat)}
    available={a:bool(ready.get(a)) and all(s["warmup_score"]==4 and s["warmup_raw_score"]==43 and
                         s["warmup_ns"]<=2_000_000_000 for s in ready[a]) for a in ARMS}
    result["available"]=available
    group_required=(split=="confirmation" and spec.get("require_each_confirmation_network",False))
    result["gate"] &= all(available.values()) and (not group_required or all(g["gate"] for g in grouped.values()))
    if not result["gate"]:
        result["comparison"]="failed"
    elif group_required and any(g["all_baseline_p95_censored"] for g in grouped.values()):
        result["comparison"]="censored_lower_bound"
    for arm in NATIVE:
        stats = [r["native_metrics"] for r in rows if r["arm"] == arm and r.get("native_metrics") is not None]
        result[f"{arm}_peak_used_c_arena_plus_ffi_bytes"] = max(
            (m["arena_used_bytes"] + m["ffi_buffer_bytes"] for m in stats), default=None)
    return result


def validate_starts(starts, pins):
    if set(starts) != set(ARMS):
        raise ValueError("Incomplete four-arm readiness")
    # Both native arms satisfy the original native build/readiness contract.
    controls = {arm: starts[arm] for arm in ("cp_sat", "choco")}
    for arm in NATIVE:
        weighted.validate_starts({"weighted": starts[arm], **controls}, pins)
    expected = ["-XX:ActiveProcessorCount=1", "-XX:+UseSerialGC", "-Xms32m", "-Xmx2g"]
    if any(s["jvm"]["jvm_flags"] != expected for s in starts["choco"]):
        raise ValueError("Weighted Choco heap or processor settings differ")


def setup_for(split):
    spec=read(PROTOCOL)
    cat=catalog(split)
    if spec["arms"]!=list(ARMS) or set(spec[split])!=set(cat) or spec["deadline_ns"]!=10_000_000_000:
        raise ValueError("Registered population or time budget differs from protocol")
    return spec,cat,[order(cat,s,i==1) for i,s in enumerate(spec["seeds"])]


def run(out,split,cache,private):
    if out.exists():
        raise FileExistsError(out)
    spec,cat,schedules=setup_for(split)
    pins=sources()
    out.mkdir(parents=True)
    shared.source_archive(out/"sources.tar.gz",pins)
    setup={"protocol":spec,"split":split,"sources":pins,"catalog":cat,"schedules":schedules,"dependencies":shared.dependencies(),
           "host":{"platform":platform.platform(),"python":platform.python_version(),"affinity":sorted(os.sched_getaffinity(0)),
                   "cpu":next((line.partition(":")[2].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                               if line.startswith("model name")),""),"compiler":subprocess.check_output(["cc","--version"],text=True).splitlines()[0]}}
    write(out/"setup.json",setup)
    summaries=[]
    for i,tasks in enumerate(schedules,1):
        services={}
        try:
            for a in ARMS:
                services[a]=Service(a)
            rows=[]
            previous=None
            for key,arm in tasks:
                if previous!=key:
                    case,oracle=model.load_case(key,cache)
                    previous=key
                service=services[arm]
                began=clock()
                reply=service.trial(case,oracle,spec["deadline_ns"],began)
                reply.row["returned_ns"]=clock()-began
                rows.append(reply.row)
                service.settle(reply,private)
                print(f"Pass {i}: {len(rows)}/{len(tasks)} caller trials",flush=True)
            starts={a:s.starts for a,s in services.items()}
            validate_starts(starts,pins)
            result=summary(rows,starts,cat,split,spec)
            write(out/f"run-{i}.json",{"rows":rows,"starts":starts,"summary":result})
            summaries.append(result)
        finally:
            for service in services.values():
                service.close()
    if sources()!=pins:
        raise ValueError("Sources changed during timed schedules")
    write(out/"verdict.json",verdict(split,summaries))
    manifest={f.name:digest(f.read_bytes()) for f in sorted(out.iterdir())}
    write(out/"manifest.json",manifest)
    (out/"manifest.sha256").write_text(digest(canonical(manifest))+"\n")
    replay(out,cache,private)


def replay(out,cache,private,expected=None):
    manifest=read(out/"manifest.json")
    receipt=digest((out/"manifest.json").read_bytes())
    names={"sources.tar.gz","setup.json","run-1.json","run-2.json","verdict.json"}
    if (receipt!=(out/"manifest.sha256").read_text().strip() or expected is not None and expected!=receipt
            or set(manifest)!=names or {f.name for f in out.iterdir()}!=names|{"manifest.sha256","manifest.json"}
            or any(digest((out/name).read_bytes())!=stamp for name,stamp in manifest.items())):
        raise ValueError("Receipt digest or file inventory changed")
    setup=read(out/"setup.json")
    if (set(setup)!={"protocol","split","sources","catalog","schedules","dependencies","host"}
            or set(setup["host"])!={"platform","python","affinity","cpu","compiler"}):
        raise ValueError("Unexpected public setup fields")
    split=setup["split"]
    if split not in ("development","confirmation"):
        raise ValueError("Unknown partition")
    spec,cat,schedules=setup_for(split)
    pins=sources()
    if (setup["sources"],setup["protocol"],setup["catalog"],setup["schedules"])!=(pins,spec,cat,schedules):
        raise ValueError("Source, schedule or data pins changed")
    shared.verify_archive(out/"sources.tar.gz",pins)
    summaries=[]
    for i,tasks in enumerate(schedules,1):
        record=read(out/f"run-{i}.json")
        if set(record)!={"rows","starts","summary"}:
            raise ValueError("Unexpected public result fields")
        validate_starts(record["starts"],pins)
        previous=None
        for row,(key,arm) in zip(record["rows"],tasks,strict=True):
            if (row["case_id"],row["arm"])!=(key,arm):
                raise ValueError("Stored request order differs")
            if key!=previous:
                case,oracle=model.load_case(key,cache)
                previous=key
            validate_row(row,case,oracle,private,spec["deadline_ns"])
        rebuilt=summary(record["rows"],record["starts"],cat,split,spec)
        if rebuilt!=record["summary"]:
            raise ValueError("Recorded summary disagrees with replay")
        summaries.append(rebuilt)
    result=verdict(split,summaries)
    if read(out/"verdict.json")!=result:
        raise ValueError("Verdict changed")
    print(json.dumps({"manifest_sha256":receipt,**result}),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("run","replay"))
    parser.add_argument("--split",choices=("development","confirmation"),default="development")
    parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--cache",type=Path,default=data.DEFAULT_CACHE)
    parser.add_argument("--witness-cache",type=Path,default=data.DEFAULT_CACHE/"private-repair-study-witnesses")
    parser.add_argument("--expected-sha256")
    parser.add_argument("--expected-sources-sha256")
    args=parser.parse_args()
    base.paths_disjoint(args.out,args.cache,args.witness_cache)
    private=base.PrivateWitnesses(args.witness_cache)
    if args.action=="replay":
        replay(args.out,args.cache,private,args.expected_sha256)
        return
    frozen=digest(canonical(sources()))
    if (args.split=="confirmation" or args.expected_sources_sha256 is not None) and args.expected_sources_sha256!=frozen:
        parser.error("Supply the published matching source inventory hash before confirmation")
    run(args.out,args.split,args.cache,private)


if __name__=="__main__":
    main()
