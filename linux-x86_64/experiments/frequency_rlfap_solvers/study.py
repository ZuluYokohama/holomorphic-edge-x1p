"""Caller-timed RLFAP performance study with independent original-XML witness replay."""
import argparse
from collections import Counter
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import platform
import random
import re
import select
import signal
import subprocess
import time
import traceback

from experiments.frequency_rlfap import benchmark
from experiments.frequency_search import study as shared


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PROTOCOL = HERE/"protocol-choco-v2.json"
CENSUS = Path(benchmark.__file__).with_name("census.json")
ARMS = ("native","cp_sat","sat_order","choco")
FIELDS = {"domains","rules","prior","max_retunes"}
clock = time.monotonic_ns
canonical, digest = shared.canonical, shared.digest


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    path.write_bytes(canonical(data))


def sources():
    files = {
        "frequency_rlfap_solvers": ("__init__.py","study.py","controls.py",PROTOCOL.name),
        "frequency_rlfap": ("__init__.py","benchmark.py","census.json"),
        "frequency_native": ("__init__.py","engine.py","solver.c"),
        "frequency_choco": ("__init__.py","engine.py","setup.py","FrequencyChoco.java"),
        "frequency_search": ("study.py",),
        "frequency_repack": ("__init__.py","benchmark.py","sources.py","protocol.json","requirements.lock"),
    }
    names = (f"experiments/{folder}/{file}" for folder,members in files.items() for file in members)
    return {name:digest((ROOT/name).read_bytes()) for name in sorted(names)}


def group(name):
    if name.startswith("Rlfap-scen"):
        return "CELAR"
    match = re.match(r"Rlfap-graph-(\d\d)(?:-|$)",name)
    if not match:
        raise ValueError(f"Unrecognized RLFAP family {name}")
    topology = {"01":"01+05","05":"01+05","06":"06+07","07":"06+07","08":"08+11","11":"08+11"}
    return "GRAPH-"+topology.get(match[1],match[1])


def cases_for(split,cache):
    census = read(CENSUS)
    if census["archive_sha256"]!=benchmark.DIGEST:
        raise ValueError("Data archive and census disagree")
    entries = {k:v for k,v in census["cases"].items() if v["split"]==split}
    admitted = {k for k,v in entries.items() if v["status"]=="witnessed"}
    cases = {case["id"]:(case,oracle) for case,oracle in benchmark.build_cases(cache,split)
             if case["id"] in admitted and oracle.label=="witnessed"}
    groups = {group(k) for k in cases}
    if set(cases)!=admitted or (len(entries),len(cases),len(groups))!={"development":(43,7,1),"confirmation":(26,12,10)}[split]:
        raise ValueError("Frozen admission or topology count changed")
    catalog = {k:{"group":group(k),"status":v["status"],"xml_sha256":v["xml_sha256"]} for k,v in entries.items()}
    return cases,catalog


def schedule(keys,seed,reverse):
    ordered = sorted(keys)
    random.Random(seed).shuffle(ordered)
    tasks = []
    for i,key in enumerate(ordered):
        start = i % len(ARMS)
        order = ARMS[start:] + ARMS[:start]
        tasks.extend([key,arm] for arm in (order[::-1] if reverse else order))
    return tasks


class Published(Exception):
    pass


def worker(arm,pipe):
    choco = None
    try:
        start = clock()
        build = choco_build = jvm = choco_warmup = None
        if arm=="native":
            from experiments.frequency_native import engine
            library = Path(engine.prepare())
            build = {"binary_sha256":digest(library.read_bytes()),"flags":list(engine.FLAGS)}
            method = engine.solve
            metrics = engine.last_metrics
        elif arm=="choco":
            from experiments.frequency_choco import engine as choco
            choco_build = choco.prepare()
            jvm = choco.start()
            method = choco.solve
            metrics = lambda: None
        else:
            from . import controls
            controls.preload(arm)
            method = getattr(controls,arm)
            metrics = lambda: None
        initialized = clock()
        warm = {"domains":[[1,3],[2,4]],"prior":[1,2],"max_retunes":2,"rules":[[0,1,"eq",1]]}
        if choco is not None:
            if choco.WARMUP!=warm:
                raise ValueError("Choco warm-up differs from other arms")
            choco_warmup = choco.warmup()
        else:
            proposals = []
            method(warm,clock()+2_000_000_000,proposals.append)
            if len(proposals)!=1 or benchmark.check(warm,proposals[0])!=0:
                raise ValueError("Synthetic warm-up failed")
        pipe.send_bytes(canonical({"kind":"ready","init_ns":initialized-start,
                                   "warmup_ns":clock()-initialized,"native_build":build,
                                   "choco_build":choco_build,"jvm":jvm,"choco_warmup":choco_warmup}))
    except Exception:
        pipe.send_bytes(canonical({"kind":"error","trace":traceback.format_exc()}))
        return
    while True:
        try:
            request = json.loads(pipe.recv_bytes())
        except EOFError:
            return
        if request is None:
            if choco is not None:
                choco.close()
            return
        def publish(plan):
            pipe.send_bytes(canonical({"kind":"candidate","plan":plan}))
            raise Published
        try:
            if set(request["case"])!=FIELDS:
                raise ValueError("Worker received non-solver fields")
            status = method(request["case"],request["deadline_ns"],publish) or "UNKNOWN"
        except Published:
            status = "PROPOSED"
        except Exception:
            status = "ERROR"
            pipe.send_bytes(canonical({"kind":"error","trace":traceback.format_exc()}))
        pipe.send_bytes(canonical({"kind":"done","status":status,"metrics":metrics(),
                                   "healthy":choco is None or choco.is_running()}))


class Service:
    def __init__(self,arm):
        self.arm = arm
        self.pipe = self.process = None
        self.starts = []
        self.jvm_fd = None
        self.start()

    def start(self):
        began = clock()
        ctx = mp.get_context("spawn")
        self.pipe,child = ctx.Pipe()
        self.process = ctx.Process(target=worker,args=(self.arm,child))
        self.process.start()
        child.close()
        if not self.pipe.poll(180 if self.arm=="choco" else 60):
            self.close()
            raise RuntimeError(f"{self.arm} startup timeout")
        ready = json.loads(self.pipe.recv_bytes())
        if ready["kind"]!="ready":
            self.close()
            raise RuntimeError(ready)
        ready["caller_ready_ns"] = clock()-began
        if self.arm=="choco":
            self.jvm_fd = os.pidfd_open(ready["jvm"]["pid"])
        self.starts.append(ready)

    def close(self):
        if self.process is not None and self.process.is_alive():
            try:
                self.pipe.send_bytes(b"null")
                self.process.join(.1)
            except (OSError,ValueError):
                pass
        shared.Service.close(self)
        if self.jvm_fd is not None:
            fd,self.jvm_fd = self.jvm_fd,None
            try:
                poll = select.poll()
                poll.register(fd,select.POLLIN)
                if not poll.poll(500):
                    signal.pidfd_send_signal(fd,signal.SIGKILL)
                    if not poll.poll(1000):
                        raise RuntimeError("JVM survived external worker cleanup")
            finally:
                os.close(fd)

    def trial(self,case,oracle,budget):
        row = {"case_id":case["id"],"arm":self.arm,"budget_ns":budget,"plan":None,"score":None,
               "first_candidate_ns":None,"normalized_end_ns":None,"verified_ns":None,"invalid":None,
               "late_proposals":[],"status":"INTERRUPTED","error":None,"native_metrics":None,"worker_healthy":None}
        began = clock()
        deadline = began + budget
        done = False

        def consume(message,cleanup=False):
            kind = message["kind"]
            if kind=="done":
                row.update(status=message["status"],native_metrics=message["metrics"],
                           worker_healthy=message.get("healthy",True))
                return True
            if kind=="error":
                row["error"] = message["trace"]
                return False
            if kind!="candidate":
                raise ValueError("Unexpected worker packet")
            plan = message["plan"]
            received = clock()-began
            try:
                normalized = benchmark.check(case,plan)
                checked = clock()-began
                original = oracle.verify(plan)
                if normalized!=original or original!=0:
                    raise ValueError("Verifier scores differ")
            except (IndexError,TypeError,ValueError) as e:
                row["invalid"] = {"plan":plan,"reason":str(e)}
                return False
            verified = clock()-began
            if cleanup:
                row["late_proposals"].append({"plan":plan,"score":original,"received_ns":received,"verified_ns":verified})
            else:
                row.update(plan=plan,score=original,first_candidate_ns=received,normalized_end_ns=checked,verified_ns=verified)
            return False
        try:
            payload = benchmark.solver_input(case)
            if set(payload)!=FIELDS:
                raise ValueError("Payload exposes information beyond solver schema")
            raw = canonical(payload)
            self.pipe.send_bytes(b'{"case":'+raw+b',"deadline_ns":'+str(deadline).encode()+b'}')
            row["payload_sha256"] = digest(raw)
            row["request_sent_ns"] = clock()-began
            while clock()<deadline and self.pipe.poll(max(0,deadline-clock())/1e9):
                done = consume(json.loads(self.pipe.recv_bytes()))
                if done or row["plan"] is not None:
                    break
        except (EOFError,BrokenPipeError,OSError) as e:
            row["error"] = str(e)
        row["returned_ns"] = clock()-began
        cleanup = clock()
        expiry = cleanup+50_000_000
        try:
            while not done and clock()<expiry and self.pipe.poll(max(0,expiry-clock())/1e9):
                done = consume(json.loads(self.pipe.recv_bytes()),True)
        except (EOFError,BrokenPipeError,OSError) as e:
            row["error"] = str(e)
        row["worker_restarted"] = not done or not row["worker_healthy"]
        if row["worker_restarted"]:
            self.close()
            self.start()
        row["cleanup_ns"] = clock()-cleanup
        return row


def timely(row):
    return row["plan"] is not None and row["returned_ns"]<=row["budget_ns"]


def valid_native_metrics(stats):
    return (stats is not None and stats["workspace_limit_bytes"]==64*1024*1024
            and 0<=stats["arena_used_bytes"]<=stats["arena_limit_bytes"]
            and 0<=stats["ffi_buffer_bytes"]<=stats["workspace_limit_bytes"]-stats["arena_limit_bytes"])


def performance(rows):
    times = sorted(r["returned_ns"] if timely(r) else r["budget_ns"] for r in rows)
    return {"requests":len(rows),"timely_verified":sum(map(timely,rows)),
            "p95_ns":times[math.ceil(.95*len(times))-1],
            "statuses":dict(sorted(Counter(r["status"] for r in rows).items()))}


def summary(rows):
    by_arm = {a:[r for r in rows if r["arm"]==a] for a in ARMS}
    arms = {}
    for arm,rr in by_arm.items():
        groups = {g:performance([r for r in rr if group(r["case_id"])==g]) for g in sorted({group(r["case_id"]) for r in rr})}
        arms[arm] = {**performance(rr),"topologies":groups,"invalid":sum(r["invalid"] is not None for r in rr),
                     "errors":sum(r["error"] is not None or r["status"] in ("INVALID","ERROR") for r in rr),
                     "false_infeasible":sum(r["status"]=="INFEASIBLE" for r in rr)}
    qualified = [a for a in ARMS[1:] if arms[a]["timely_verified"]>0 and not any(arms[a][k] for k in ("invalid","errors","false_infeasible"))]
    best = min((arms[a]["p95_ns"] for a in qualified),default=None)
    required = {r["case_id"] for a in ARMS[1:] for r in by_arm[a] if timely(r)}
    solved = {r["case_id"] for r in by_arm["native"] if timely(r)}
    clean = all(not any(s[k] for k in ("invalid","errors","false_infeasible")) for s in arms.values())
    return {"arms":arms,"qualified_controls":qualified,"fastest_controls":[a for a in qualified if arms[a]["p95_ns"]==best],
            "baseline_cases_missed_by_native":sorted(required-solved),"clean":clean,
            "candidate_meets_run_gate":bool(clean and len(qualified)==len(ARMS)-1 and solved and required<=solved
                                            and 4*arms["native"]["p95_ns"]<=3*best)}


def verdict(split,gates):
    return {"split":split,"run_gates":gates,"both_pass":all(gates) and len(gates)==2,
            "qualified_on_confirmation":split=="confirmation" and len(gates)==2 and all(gates)}


def run(split,out,cache):
    if out.exists():
        raise FileExistsError(out)
    protocol = read(PROTOCOL)
    if protocol["arms"]!=list(ARMS):
        raise ValueError("Solver registration does not match protocol")
    origin = sources()
    cases,catalog = cases_for(split,cache)
    out.mkdir(parents=True)
    shared.source_archive(out/"sources.tar.gz",origin)
    orders = [schedule(cases,seed,i==1) for i,seed in enumerate(protocol["seeds"])]
    setup = {"protocol":protocol,"sources":origin,"archive_sha256":benchmark.DIGEST,"split":split,"catalog":catalog,
             "dependencies":shared.dependencies(),"orders":orders,"host":{"platform":platform.platform(),
             "python":platform.python_version(),"processor":platform.machine(),"affinity":sorted(os.sched_getaffinity(0)),
             "cpu":next((x.partition(":")[2].strip() for x in Path("/proc/cpuinfo").read_text().splitlines() if x.startswith("model name")),""),
             "compiler":subprocess.check_output(["cc","--version"],text=True).splitlines()[0]}}
    write(out/"setup.json",setup)
    gates = []
    for i,order in enumerate(orders):
        services = {}
        try:
            for arm in ARMS:
                services[arm] = Service(arm)
            rows = []
            for key,arm in order:
                rows.append(services[arm].trial(*cases[key],protocol["deadline_ns"]))
                if len(rows)%6==0:
                    print(f"Pass {i+1}: completed {len(rows)}/{len(order)} caller trials",flush=True)
            result = summary(rows)
            write(out/f"run-{i+1}.json",{"rows":rows,"summary":result,"starts":{a:s.starts for a,s in services.items()}})
            gates.append(result["candidate_meets_run_gate"])
        finally:
            for s in services.values():
                s.close()
    if sources()!=origin:
        raise ValueError("Sources changed during measurement")
    write(out/"verdict.json",verdict(split,gates))
    manifest = {p.name:digest(p.read_bytes()) for p in sorted(out.iterdir())}
    write(out/"manifest.json",manifest)
    (out/"manifest.sha256").write_text(digest(canonical(manifest))+"\n")
    replay(out,cache)


def replay(out,cache,expected=None):
    manifest = read(out/"manifest.json")
    receipt = digest((out/"manifest.json").read_bytes())
    named = {"sources.tar.gz","setup.json","run-1.json","run-2.json","verdict.json"}
    if (receipt!=(out/"manifest.sha256").read_text().strip() or expected is not None and expected!=receipt or
            set(manifest)!=named or {p.name for p in out.iterdir()}!=named|{"manifest.sha256","manifest.json"}):
        raise ValueError("Unexpected receipt identity or contents")
    if any(digest((out/name).read_bytes())!=h for name,h in manifest.items()):
        raise ValueError("Artifact changed")
    setup = read(out/"setup.json")
    protocol = read(PROTOCOL)
    if setup["protocol"]["version"]=="rlfap-native-ac3-v1":
        raise ValueError("Replay this 3-arm archive with its complete measured sources; see celar-three-arm-v1.md")
    if setup["sources"]!=sources() or setup["protocol"]!=protocol or setup["archive_sha256"]!=benchmark.DIGEST:
        raise ValueError("Source, data or protocol pin changed")
    shared.verify_archive(out/"sources.tar.gz",setup["sources"])
    split = setup["split"]
    cases,catalog = cases_for(split,cache)
    orders = [schedule(cases,seed,i==1) for i,seed in enumerate(protocol["seeds"])]
    if setup["catalog"]!=catalog or setup["orders"]!=orders:
        raise ValueError("Census or schedule changed")
    gates = []
    for i,order in enumerate(orders):
        run_data = read(out/f"run-{i+1}.json")
        for a,starts in run_data["starts"].items():
            if not starts or any(s["kind"]!="ready" or s["caller_ready_ns"]<s["warmup_ns"] or
                                 (a=="native")!=(s["native_build"] is not None) for s in starts):
                raise ValueError("Invalid worker readiness receipt")
            if a=="choco":
                for s in starts:
                    b,w,j = s["choco_build"],s["choco_warmup"],s["jvm"]
                    if (not b or b["java_source_sha256"]!=setup["sources"]["experiments/frequency_choco/FrequencyChoco.java"]
                            or any(not re.fullmatch("[0-9a-f]{64}",b[k]) for k in ("jdk_sha256","jar_sha256","class_sha256"))
                            or j["jvm_flags"]!=b["jvm_flags"] or j["pid"]<=0 or j["startup_ns"]<=0
                            or w["warmup_status"]!="FEASIBLE" or w["warmup_requests"]!=1):
                        raise ValueError("Missing or inconsistent Choco worker runtime identity")
        if set(run_data["starts"])!=set(ARMS):
            raise ValueError("Missing worker readiness receipt")
        for row,(key,arm) in zip(run_data["rows"],order,strict=True):
            case,oracle = cases[key]
            if (row["case_id"],row["arm"],row["budget_ns"])!=(key,arm,protocol["deadline_ns"]):
                raise ValueError("Unexpected case, solver or deadline")
            if not row["error"] and row.get("payload_sha256")!=digest(canonical(benchmark.solver_input(case))):
                raise ValueError("Solver received different data")
            if row.get("request_sent_ns",0)>row["returned_ns"] or min(row["returned_ns"],row["cleanup_ns"])<0:
                raise ValueError("Inconsistent caller clock")
            if row["plan"] is not None:
                if (benchmark.check(case,row["plan"])!=row["score"] or oracle.verify(row["plan"])!=row["score"]
                    or row["score"]!=0):
                    raise ValueError("Witness did not independently verify")
                times = [row[k] for k in ("request_sent_ns","first_candidate_ns","normalized_end_ns","verified_ns","returned_ns")]
                if times!=sorted(times):
                    raise ValueError("Witness timestamps out of order")
            elif any(row[k] is not None for k in ("score","first_candidate_ns","normalized_end_ns","verified_ns")):
                raise ValueError("Score or timestamps without witness")
            for late in row["late_proposals"]:
                if benchmark.check(case,late["plan"])!=0 or oracle.verify(late["plan"])!=0 or late["score"]!=0:
                    raise ValueError("Invalid late witness")
            if row["invalid"] is not None:
                try:
                    benchmark.check(case,row["invalid"]["plan"])
                    oracle.verify(row["invalid"]["plan"])
                except (ValueError,IndexError,TypeError):
                    pass
                else:
                    raise ValueError("Claimed invalid proposal is valid")
            stats = row["native_metrics"]
            if arm=="native" and row["status"] not in ("INTERRUPTED","ERROR"):
                if not valid_native_metrics(stats):
                    raise ValueError("Native arena receipt missing or outside limit")
        rebuilt = summary(run_data["rows"])
        if run_data["summary"]!=rebuilt:
            raise ValueError("Summary changed")
        gates.append(rebuilt["candidate_meets_run_gate"])
    if read(out/"verdict.json")!=verdict(split,gates):
        raise ValueError("Verdict changed")
    print(json.dumps({"manifest_sha256":receipt,"split":split,"run_gates":gates}),flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("run","replay"))
    parser.add_argument("--split",choices=("development","confirmation"),default="development")
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--cache",type=Path,default=benchmark.DEFAULT_CACHE)
    parser.add_argument("--expected-sha256")
    args = parser.parse_args()
    if args.action=="run":
        run(args.split,args.out,args.cache)
    else:
        replay(args.out,args.cache,args.expected_sha256)


if __name__=="__main__":
    main()
