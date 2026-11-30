"""Caller-timed exact weighted frequency threshold study with owner-only private allocations."""
import argparse
from collections import Counter
from decimal import Decimal
from itertools import product
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import platform
import random
import subprocess
from time import monotonic_ns as clock

from experiments.frequency_cost259 import sources as data, weighted as model
from experiments.frequency_cost259_solvers import study as base
from experiments.frequency_search import study as shared

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PROTOCOL = HERE / "protocol.json"
ARMS = ("weighted", "cp_sat", "choco")
FIELDS = set(model.FIELDS)
canonical, digest, read, write = base.canonical, base.digest, base.read, base.write


def sources():
    pins = base.sources()
    extra = {
        "frequency_cost259": ("weighted.py", "weighted-census.json", "audit_weighted.py", "test_weighted.py"),
        "frequency_weighted": ("__init__.py","engine.py","solver.c","test_engine.py"),
        "frequency_weighted_study": ("__init__.py","controls.py","choco.py","FrequencyChoco.java",
                                     "protocol.json","study.py","test_study.py","test_controls.py"),
    }
    for package, names in extra.items():
        for filename in names:
            name = f"experiments/{package}/{filename}"
            pins[name] = digest((ROOT/name).read_bytes())
    return dict(sorted(pins.items()))


def catalog(split):
    networks = read(model.MANIFEST)["networks"]
    keys = model.DEVELOPMENT if split=="development" else model.CONFIRMATION
    fields = ("group","scenario_sha256","carriers","hard_rules","cost_pairs","domain_entries",
              "best_verified_units","scale","raw_scale","fixed_channels","significance","max_tolerable")
    if set(keys)!={k for k,c in networks.items() if c["split"]==split}:
        raise ValueError("Admission differs from frozen source census")
    return {k:{f:networks[k][f] for f in fields} for k in keys}


def synthetic():
    # Two distinct channels are required. Both orientations cost exactly 0.04 after
    # source significance filtering and 0.043 before it.
    src = data.Source("synthetic",frozenset((0,1)),1,1,(0,0,0,0),Decimal(".01"),Decimal(1),
                      {1:("same-site",1,set(),None),2:("same-site",1,set(),None)},
                      {(1,2):(None,False,(Decimal(".11"),Decimal(".04"))),
                       (2,1):(None,False,(Decimal(".08"),Decimal(".003")))},{})
    oracle = model.SourceOracle(src,4,"synthetic")
    return {"id":"synthetic",**model.compile_case(src,4,oracle.scale)},oracle


def compare_plan(case,oracle,plan):
    normalized = model.check(case,plan)
    raw,filtered = oracle.source_costs(plan)
    if not 0<=filtered<=case["budget"] or filtered!=normalized:
        raise ValueError("Source and normalized objective or threshold disagree")
    return raw,filtered


def worker(arm,pipe):
    try:
        started = clock()
        build = jvm = None
        if arm=="weighted":
            from experiments.frequency_weighted import engine
            lib = Path(engine.prepare())
            build = {"binary_sha256":digest(lib.read_bytes()),"flags":list(engine.FLAGS)}
            solve,metrics = engine.solve,engine.last_metrics
        elif arm=="choco":
            from . import choco as engine
            build,jvm = engine.prepare(),engine.start()
            solve,metrics = engine.solve,lambda:None
        else:
            from ortools.sat.python import cp_model
            from .controls import cp_sat as solve
            metrics = lambda:None
        pipe.send_bytes(canonical({"kind":"ready","init_ns":clock()-started,"build":build,"jvm":jvm}))
    except Exception as err:
        pipe.send_bytes(canonical({"kind":"error","error_type":type(err).__name__}))
        return
    while True:
        try:
            req = json.loads(pipe.recv_bytes())
        except EOFError:
            return
        if req is None:
            if arm=="choco":
                engine.close()
            return
        def publish(plan):
            pipe.send_bytes(canonical({"kind":"candidate","plan":plan}))
            raise base.Published
        try:
            if set(req["case"])!=FIELDS:
                raise ValueError("Worker received fields outside the solver contract")
            status = solve(req["case"],req["deadline_ns"],publish)
        except base.Published:
            status = "PROPOSED"
        except Exception as err:
            status = "ERROR"
            pipe.send_bytes(canonical({"kind":"error","error_type":type(err).__name__}))
        pipe.send_bytes(canonical({"kind":"done","status":status,"metrics":metrics(),
                                   "healthy":arm!="choco" or engine.is_running()}))


def public_row(row):
    # Extend the immutable zero-budget schema without altering any original module globals.
    if "raw_score" not in row:
        raise ValueError("Missing original-source score")
    normalized = {k:v for k,v in row.items() if k!="raw_score"}
    stats = normalized["native_metrics"]
    if stats is not None:
        extra = ("fixed_pair_checks","budget_prunes")
        if any(type(stats.get(k)) is not int or stats[k]<0 for k in extra):
            raise ValueError("Missing weighted native metrics")
        normalized["native_metrics"] = {k:v for k,v in stats.items() if k not in extra}
    base.public_row(normalized)
    if row["witness_sha256"] is None:
        if row["score"] is not None or row["raw_score"] is not None:
            raise ValueError("Missing witness for score")
    elif any(type(row[k]) is not int or row[k]<0 for k in ("score","raw_score")):
        raise ValueError("Invalid exact score representation")


class Service(base.Service):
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

    def trial(self,case,oracle,budget,begin):
        row = {"case_id":case["id"],"arm":self.arm,"budget_ns":budget,"score":None,"raw_score":None,"witness_sha256":None,
               "invalid_sha256":None,"late":[],"first_candidate_ns":None,"normalized_end_ns":None,"verified_ns":None,
               "request_sent_ns":None,"error_type":None,"status":"INTERRUPTED","native_metrics":None}
        plans = []
        acknowledgement = None
        deadline = begin+budget

        def consume(message,late):
            if message["kind"]=="done":
                row.update(status=message["status"],native_metrics=message["metrics"])
                return message["healthy"]
            if message["kind"]=="error":
                row["error_type"]=message["error_type"]
                return None
            if message["kind"]!="candidate":
                raise ValueError("Unexpected solver packet")
            proposed = message["plan"]
            received = clock()-begin
            plans.append(proposed)
            try:
                normalized = model.check(case,proposed)
                checked = clock()-begin
                raw,score = oracle.source_costs(proposed)
                if normalized!=score or not 0<=score<=case["budget"]:
                    raise ValueError("Source and normalized cost or budget disagree")
            except (ValueError,TypeError,IndexError):
                row["invalid_sha256"] = digest(canonical(proposed))
                return None
            verified = clock()-begin
            sha = digest(canonical(proposed))
            if late:
                row["late"].append({"witness_sha256":sha,"received_ns":received,"verified_ns":verified})
            else:
                row.update(score=score,raw_score=raw,witness_sha256=sha,first_candidate_ns=received,
                           normalized_end_ns=checked,verified_ns=verified)
            return None
        try:
            payload = model.solver_input(case)
            if set(payload)!=FIELDS:
                raise ValueError("Unexpected solver fields")
            raw = canonical(payload)
            row.update(payload_sha256=digest(raw),payload_bytes=len(raw))
            self.wire.send(b'{"case":'+raw+b',"deadline_ns":'+str(deadline).encode()+b'}',deadline)
            row["request_sent_ns"]=clock()-begin
            while clock()<deadline:
                msg=self.wire.receive(deadline)
                if msg is None:
                    break
                acknowledgement=consume(msg,False)
                if acknowledgement is not None or row["witness_sha256"] is not None:
                    break
        except TimeoutError:
            row["status"]="DELIVERY_TIMEOUT"
        except (EOFError,OSError) as err:
            row["error_type"]=type(err).__name__
        return base.Reply(row,plans,consume,acknowledgement)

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


def metrics(rows):
    n=len(rows)
    solved=sum(base.timely(r) for r in rows)
    times=sorted(r["returned_ns"] if base.timely(r) else r["budget_ns"] for r in rows)
    rank=math.ceil(.95*n)
    return {"requests":n,"verified":solved,"p95_ns":times[rank-1],"p95_censored":solved<rank,
            "invalid":sum(r["invalid_sha256"] is not None for r in rows),
            "errors":sum(r["error_type"] is not None or r["status"] in ("ERROR","INVALID") for r in rows),
            "false_infeasible":sum(r["status"]=="INFEASIBLE" for r in rows),
            "statuses":dict(sorted(Counter(r["status"] for r in rows).items()))}


def comparison(rows):
    by={a:metrics([r for r in rows if r["arm"]==a]) for a in ARMS}
    fastest=min(by[a]["p95_ns"] for a in ARMS[1:])
    clean=all(not any(m[k] for k in ("invalid","errors","false_infeasible")) for m in by.values())
    full=by["weighted"]["verified"]==by["weighted"]["requests"]
    passed=clean and full and 4*by["weighted"]["p95_ns"]<=3*fastest and by["weighted"]["p95_ns"]<fastest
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
    stats=[r["native_metrics"] for r in rows if r.get("native_metrics") is not None and r["arm"]=="weighted"]
    result["weighted_peak_used_c_arena_plus_ffi_bytes"]=max((s["arena_used_bytes"]+s["ffi_buffer_bytes"] for s in stats),default=None)
    return result


def verdict(split,results):
    gates=[r["gate"] for r in results]
    passed=len(gates)==2 and all(gates)
    return {"split":split,"run_gates":gates,"gate_reproduced":passed,"qualified_on_confirmation":split=="confirmation" and passed,
            "comparison":"failed" if not passed else ("censored_lower_bound" if any(r["comparison"]=="censored_lower_bound" for r in results) else "observed_comparative"),
            "network_run_gates":{g:[r["networks"][g]["gate"] for r in results] for g in results[0]["networks"]}}


def validate_starts(starts,pins):
    if set(starts)!=set(ARMS) or not all(starts.values()):
        raise ValueError("Incomplete backend readiness")
    case,oracle=synthetic()
    answers=set()
    for p in product(*case["domains"]):
        try:
            raw,filtered=compare_plan(case,oracle,p)
            if (raw,filtered)==(43,4):
                answers.add(digest(canonical(p)))
        except ValueError:
            pass
    expected_payload=digest(canonical(model.solver_input(case)))
    fields={"kind","init_ns","build","jvm","cold_ready_ns","warmup_score","warmup_raw_score","warmup_ns",
            "warmup_witness_sha256","warmup_payload_sha256","caller_ready_ns"}
    for a,records in starts.items():
        for s in records:
            if (set(s)!=fields or s["kind"]!="ready" or s["warmup_payload_sha256"]!=expected_payload
                    or s["warmup_witness_sha256"] not in answers or (s["warmup_raw_score"],s["warmup_score"])!=(43,4)
                    or not 0<s["warmup_ns"]<=2_000_000_000 or not 0<s["cold_ready_ns"]<s["caller_ready_ns"]):
                raise ValueError("Positive-cost readiness receipt changed")
            b=s["build"]
            if a=="cp_sat" and (b is not None or s["jvm"] is not None):
                raise ValueError("Unexpected CP-SAT build fields")
            if a=="weighted" and (set(b)!={"binary_sha256","flags"} or len(b["binary_sha256"])!=64 or s["jvm"] is not None):
                raise ValueError("Invalid native build identity")
            if a=="choco":
                expected={"java","jar","classes","jdk_sha256","jar_sha256","java_source_sha256","jvm_flags",
                          "javac_flags","class_sha256","setpriv"}
                if (set(b)!=expected or b["java_source_sha256"]!=pins["experiments/frequency_weighted_study/FrequencyChoco.java"]
                        or any(len(b[k])!=64 for k in ("jdk_sha256","jar_sha256","class_sha256"))
                        or set(s["jvm"])!={"startup_ns","pid","jvm_flags"} or s["jvm"]["jvm_flags"]!=b["jvm_flags"]):
                    raise ValueError("Invalid Java build identity")


def validate_row(row,case,oracle,private,budget):
    public_row(row)
    raw=canonical(model.solver_input(case))
    if row["payload_sha256"]!=digest(raw) or row["payload_bytes"]!=len(raw):
        raise ValueError("Reconstructed private request differs")
    if row["budget_ns"]!=budget or min(row["returned_ns"],row["cleanup_ns"])<0:
        raise ValueError("Caller clock changed")
    sent=row["request_sent_ns"]
    if sent is not None and not 0<=sent<=row["returned_ns"]:
        raise ValueError("Invalid delivery time")
    if row["witness_sha256"] is not None:
        original,exact=compare_plan(case,oracle,private.load(row["witness_sha256"]))
        if (original,exact)!=(row["raw_score"],row["score"]):
            raise ValueError("Recorded objective changed")
        times=[row[k] for k in ("request_sent_ns","first_candidate_ns","normalized_end_ns","verified_ns","returned_ns")]
        if times!=sorted(times):
            raise ValueError("Recorded response clock changed")
    elif any(row[k] is not None for k in ("first_candidate_ns","normalized_end_ns","verified_ns")):
        raise ValueError("Missing witness for response")
    for item in row["late"]:
        compare_plan(case,oracle,private.load(item["witness_sha256"]))
        if not row["returned_ns"]<=item["received_ns"]<=item["verified_ns"]:
            raise ValueError("Invalid late response clock")
    if row["invalid_sha256"] is not None:
        plan=private.load(row["invalid_sha256"])
        try:
            compare_plan(case,oracle,plan)
        except (ValueError,TypeError,IndexError):
            pass
        else:
            raise ValueError("Reported invalid proposal is valid")
    if row["arm"]=="weighted" and row["status"] not in ("INTERRUPTED","ERROR","DELIVERY_TIMEOUT"):
        m=row["native_metrics"]
        if (not m or m["workspace_limit_bytes"]!=64*1024*1024 or not 0<=m["arena_used_bytes"]<=m["arena_limit_bytes"]
                or not 0<=m["ffi_buffer_bytes"]<=m["workspace_limit_bytes"]-m["arena_limit_bytes"]):
            raise ValueError("Native + FFI workspace accounting differs")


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
    parser.add_argument("--witness-cache",type=Path,default=data.DEFAULT_CACHE/"private-weighted-witnesses")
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
