"""Time a frozen four-arm solver comparison without publishing Bradford data or allocations."""
import argparse
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import platform
import random
import select
import signal
import socket
import struct
import subprocess
from tempfile import NamedTemporaryFile
import time

from experiments.frequency_cost259 import benchmark as model
from experiments.frequency_cost259 import sources as data
from experiments.frequency_search import study as shared

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PROTOCOL = HERE/"protocol.json"
ARMS = ("shift","cp_sat","sat_order","choco")
FIELDS = {"domains","rules","prior","max_retunes"}
clock = time.monotonic_ns
canonical, digest = shared.canonical, shared.digest


def read(path):
    return json.loads(path.read_bytes())


def write(path,value):
    path.write_bytes(canonical(value))


def sources():
    files = {
        "frequency_cost259_solvers":("__init__.py","study.py","protocol.json","test_study.py"),
        "frequency_cost259":("__init__.py","benchmark.py","sources.py","sources.json","census.json"),
        "frequency_shift":("__init__.py","engine.py","solver.c"),
        "frequency_native":("__init__.py","engine.py"),
        "frequency_rlfap_solvers":("__init__.py","controls.py"),
        "frequency_choco":("__init__.py","engine.py","setup.py","FrequencyChoco.java"),
        "frequency_search":("study.py",),
        "frequency_repack":("__init__.py","benchmark.py","sources.py","protocol.json","requirements.lock"),
    }
    names = (f"experiments/{folder}/{name}" for folder,members in files.items() for name in members)
    return {n:digest((ROOT/n).read_bytes()) for n in sorted(names)}


def catalog():
    source = read(data.HERE/"census.json")["scenarios"]
    result = {}
    for name,v in source.items():
        if v["label"]!="witnessed" or v["split"]!="confirmation":
            continue
        shape = v["preflight"]
        if v["group"]!="Bradford" or set(shape["rule_counts"])!={"gt"}:
            raise ValueError("Published worker schema or network changed")
        result[name] = {"group":v["group"],"label":v["label"],"source_sha256":data.SOURCES[name]["sha256"],
                        "carriers":v["carriers"],"rules":shape["rule_counts"]["gt"],
                        "domain_entries":shape["domain_entries"],"payload_bytes":shape["compact_payload_bytes"]}
    if len(result)!=8:
        raise ValueError("Frozen Bradford population changed")
    return result


def load_case(key,cache):
    source = data.load(cache,key)
    return dict(id=key,**model.compile_case(source)),model.SourceOracle(source,"witnessed","Bradford")


def synthetic():
    cells = {1:("a",1,set(),None),2:("b",1,set(),None)}
    relations = {(1,2):(None,False,(Decimal("0.01"),Decimal("0.02")))}
    src = data.Source("synthetic",frozenset(range(4)),0,1,(0,0,0,0),Decimal(0),Decimal(1),cells,relations,{})
    return dict(id="synthetic",**model.compile_case(src)),model.SourceOracle(src)


class PrivateWitnesses:
    def __init__(self,path):
        self.path = Path(path).resolve()
        if self.path==ROOT or ROOT in self.path.parents:
            raise ValueError("Private allocations must be outside the repository")
        self.path.mkdir(parents=True,exist_ok=True,mode=0o700)
        if self.path.stat().st_mode & 0o077:
            raise ValueError("Private witness directory must be owner-only")

    def save(self,plan):
        raw = canonical(plan)
        key = digest(raw)
        dest = self.path/key
        if not dest.exists():
            with NamedTemporaryFile(dir=self.path,delete=False) as f:
                f.write(raw)
            tmp = Path(f.name)
            try:
                try:
                    os.link(tmp,dest)
                except FileExistsError:
                    pass
            finally:
                tmp.unlink()
        if dest.stat().st_mode & 0o077 or digest(dest.read_bytes())!=key:
            raise ValueError("Private witness cache is inconsistent")
        return key

    def load(self,key):
        if len(key)!=64 or any(c not in "0123456789abcdef" for c in key):
            raise ValueError("Bad witness digest")
        raw = (self.path/key).read_bytes()
        if digest(raw)!=key:
            raise ValueError("Private witness changed")
        return json.loads(raw)


class Wire:
    """Deadline-aware parent endpoint using the standard multiprocessing Connection frame."""
    def __init__(self,pipe):
        self.socket = socket.socket(fileno=os.dup(pipe.fileno()))
        self.incoming = bytearray()

    def send(self,body,end):
        message = memoryview(struct.pack("!i",len(body))+body)
        while message:
            wait = (end-clock())/1e9
            if wait<=0 or not select.select([], [self.socket], [], wait)[1]:
                raise TimeoutError
            try:
                count = self.socket.send(message,socket.MSG_DONTWAIT)
            except BlockingIOError:
                continue
            if not count:
                raise EOFError
            message = message[count:]

    def receive(self,end):
        while True:
            if len(self.incoming)>=4:
                n, = struct.unpack_from("!i",self.incoming)
                if not 0<=n<=16*1024*1024:
                    raise ValueError("Worker response exceeds frame limit")
                if len(self.incoming)>=4+n:
                    body = bytes(self.incoming[4:4+n])
                    del self.incoming[:4+n]
                    return json.loads(body)
            wait = (end-clock())/1e9
            if wait<=0 or not select.select([self.socket],[],[],wait)[0]:
                return None
            try:
                chunk = self.socket.recv(65536,socket.MSG_DONTWAIT)
            except BlockingIOError:
                continue
            if not chunk:
                raise EOFError
            self.incoming.extend(chunk)


class Published(Exception):
    pass


def worker(arm,pipe):
    try:
        began = clock()
        build = jvm = None
        if arm=="shift":
            from experiments.frequency_shift import engine
            lib = Path(engine.prepare())
            build = {"binary_sha256":digest(lib.read_bytes()),"flags":list(engine.FLAGS)}
            solve,metrics = engine.solve,engine.last_metrics
        elif arm=="choco":
            from experiments.frequency_choco import engine
            build,jvm = engine.prepare(),engine.start()
            solve,metrics = engine.solve,lambda:None
        else:
            from experiments.frequency_rlfap_solvers import controls
            controls.preload(arm)
            solve,metrics = getattr(controls,arm),lambda:None
        pipe.send_bytes(canonical({"kind":"ready","init_ns":clock()-began,"build":build,"jvm":jvm}))
    except Exception as e:
        pipe.send_bytes(canonical({"kind":"error","error_type":type(e).__name__}))
        return
    while True:
        try:
            request = json.loads(pipe.recv_bytes())
        except EOFError:
            return
        if request is None:
            if arm=="choco":
                engine.close()
            return
        def publish(plan):
            pipe.send_bytes(canonical({"kind":"candidate","plan":plan}))
            raise Published
        try:
            case = request["case"]
            if set(case)!=FIELDS:
                raise ValueError("Unexpected solver fields")
            status = solve(case,request["deadline_ns"],publish)
        except Published:
            status = "PROPOSED"
        except Exception as e:
            status = "ERROR"
            pipe.send_bytes(canonical({"kind":"error","error_type":type(e).__name__}))
        pipe.send_bytes(canonical({"kind":"done","status":status,"metrics":metrics(),
                                   "healthy":arm!="choco" or engine.is_running()}))


def timely(row):
    return row["witness_sha256"] is not None and row["returned_ns"]<=row["budget_ns"]


def paths_disjoint(public,source_cache,private):
    dest = public.resolve()
    for protected in (Path(source_cache).resolve(),Path(private).resolve()):
        if dest==protected or dest in protected.parents or protected in dest.parents:
            raise ValueError("Keep public run output separate from cached source and witnesses")


def public_row(row):
    fields = {"case_id","arm","budget_ns","score","witness_sha256","invalid_sha256","late","first_candidate_ns",
              "normalized_end_ns","verified_ns","request_sent_ns","error_type","status","native_metrics",
              "returned_ns","worker_restarted","cleanup_ns","payload_bytes","payload_sha256"}
    if set(row)!=fields or any(set(x)!={"witness_sha256","received_ns","verified_ns"} for x in row["late"]):
        raise ValueError("Unrecognized public result fields")
    if row["status"] not in ("PROPOSED","FEASIBLE","INFEASIBLE","UNKNOWN","RESOURCE_LIMIT","INVALID","ERROR","INTERRUPTED","DELIVERY_TIMEOUT"):
        raise ValueError("Unexpected worker status")
    for key in ("witness_sha256","invalid_sha256","payload_sha256"):
        value = row[key]
        if value is not None and (type(value) is not str or len(value)!=64 or any(c not in "0123456789abcdef" for c in value)):
            raise ValueError("Invalid public result hash")
    stats = row["native_metrics"]
    if stats is not None:
        allowed = {"decisions","arc_revisions","arena_limit_bytes","arena_used_bytes","ffi_buffer_bytes","workspace_limit_bytes"}
        if set(stats)!=allowed or any(type(x) is not int or x<0 for x in stats.values()):
            raise ValueError("Unexpected solver telemetry")


@dataclass
class Reply:
    row: dict
    plans: list
    consume: object
    acknowledgement: bool | None


class Service:
    def __init__(self,arm):
        self.arm = arm
        self.starts = []
        self.process = self.pipe = self.wire = self.jvm_fd = None
        self.start()

    def start(self):
        ctx = mp.get_context("spawn")
        start = clock()
        self.pipe,child = ctx.Pipe()
        self.wire = Wire(self.pipe)
        self.process = ctx.Process(target=worker,args=(self.arm,child))
        self.process.start()
        child.close()
        try:
            ready = self.wire.receive(start+180_000_000_000)
            if not ready or ready["kind"]!="ready":
                raise RuntimeError(f"{self.arm} initialization failed")
            if self.arm=="choco":
                self.jvm_fd = os.pidfd_open(ready["jvm"]["pid"])
            ready["cold_ready_ns"] = clock()-start
            case,oracle = synthetic()
            began = clock()
            reply = self.trial(case,oracle,2_000_000_000,began)
            row = reply.row
            row["returned_ns"] = clock()-began
            healthy = self.drain(reply)
            if len(reply.plans)!=1 or not timely(row) or not healthy or row["score"]!=0:
                raise RuntimeError(f"{self.arm} failed the common verified synthetic request")
            ready.update(warmup_ns=row["returned_ns"],warmup_score=0,warmup_witness_sha256=row["witness_sha256"],
                         warmup_payload_sha256=row["payload_sha256"],caller_ready_ns=clock()-start)
            self.starts.append(ready)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.process is not None and self.process.is_alive():
            try:
                self.wire.send(b"null",clock()+20_000_000)
                self.process.join(.1)
            except (EOFError,OSError,TimeoutError):
                pass
        shared.Service.close(self)
        if self.wire:
            self.wire.socket.close()
        if self.jvm_fd is not None:
            fd,self.jvm_fd = self.jvm_fd,None
            try:
                poll = select.poll()
                poll.register(fd,select.POLLIN)
                if not poll.poll(500):
                    signal.pidfd_send_signal(fd,signal.SIGKILL)
                    if not poll.poll(1000):
                        raise RuntimeError("JVM survived external watchdog cleanup")
            finally:
                os.close(fd)

    def trial(self,case,oracle,budget,begin):
        # Bodies live in memory until the paid clock stops. These fields alone can leave the process.
        row = {"case_id":case["id"],"arm":self.arm,"budget_ns":budget,"score":None,"witness_sha256":None,
               "invalid_sha256":None,"late":[],"first_candidate_ns":None,"normalized_end_ns":None,"verified_ns":None,
               "request_sent_ns":None,"error_type":None,"status":"INTERRUPTED","native_metrics":None}
        plans = []
        acknowledgement = None
        deadline = begin+budget

        def consume(message,late):
            if message["kind"]=="done":
                row.update(status=message["status"],native_metrics=message["metrics"])
                return message["healthy"]
            elif message["kind"]=="error":
                row["error_type"] = message["error_type"]
            elif message["kind"]=="candidate":
                plan = message["plan"]
                received = clock()-begin
                plans.append(plan)
                try:
                    norm = model.check(case,plan)
                    checked = clock()-begin
                    if oracle.verify(plan)!=norm or norm!=0:
                        raise ValueError("Objectives disagree")
                except (ValueError,TypeError,IndexError):
                    row["invalid_sha256"] = digest(canonical(plan))
                    return
                verified = clock()-begin
                key = digest(canonical(plan))
                if late:
                    row["late"].append({"witness_sha256":key,"received_ns":received,"verified_ns":verified})
                else:
                    row.update(witness_sha256=key,score=0,first_candidate_ns=received,
                               normalized_end_ns=checked,verified_ns=verified)
            else:
                raise ValueError("Unexpected worker message")
        try:
            payload = model.solver_input(case)
            if set(payload)!=FIELDS:
                raise ValueError("Unexpected outgoing schema")
            raw = canonical(payload)
            row.update(payload_sha256=digest(raw),payload_bytes=len(raw))
            self.wire.send(b'{"case":'+raw+b',"deadline_ns":'+str(deadline).encode()+b'}',deadline)
            row["request_sent_ns"] = clock()-begin
            while clock()<deadline:
                message = self.wire.receive(deadline)
                if message is None:
                    break
                acknowledgement = consume(message,False)
                if acknowledgement is not None or row["witness_sha256"] is not None:
                    break
        except TimeoutError:
            row["status"] = "DELIVERY_TIMEOUT"
        except (EOFError,BrokenPipeError,OSError) as e:
            row["error_type"] = type(e).__name__
        return Reply(row,plans,consume,acknowledgement)

    def drain(self,reply):
        row = reply.row
        cleanup = clock()
        if row["request_sent_ns"] is not None:
            try:
                while reply.acknowledgement is None and clock()<cleanup+50_000_000:
                    message = self.wire.receive(cleanup+50_000_000)
                    if message is None:
                        break
                    reply.acknowledgement = reply.consume(message,True)
            except (EOFError,BrokenPipeError,OSError) as e:
                row["error_type"] = type(e).__name__
        return reply.acknowledgement is True

    def settle(self,reply,private):
        cleanup = clock()
        row = reply.row
        healthy = self.drain(reply)
        row["worker_restarted"] = not healthy
        if not healthy:
            self.close()
            self.start()
        recorded = {h for h in (row["witness_sha256"],row["invalid_sha256"]) if h}
        recorded.update(v["witness_sha256"] for v in row["late"])
        if {private.save(p) for p in reply.plans}!=recorded:
            raise ValueError("Private witness inventory differs")
        row["cleanup_ns"] = clock()-cleanup
        public_row(row)


def order(keys,seed,reverse):
    keys = sorted(keys)
    random.Random(seed).shuffle(keys)
    tasks = []
    for i,key in enumerate(keys):
        arm_order = ARMS[i%len(ARMS):]+ARMS[:i%len(ARMS)]
        tasks.extend([key,arm] for arm in (arm_order[::-1] if reverse else arm_order))
    return tasks


def summarize(rows,ready):
    arms = {}
    for a in ARMS:
        mine = [r for r in rows if r["arm"]==a]
        times = sorted(r["returned_ns"] if timely(r) else r["budget_ns"] for r in mine)
        ranks = math.ceil(.95*len(times))
        arms[a] = {"requests":len(mine),"verified":sum(map(timely,mine)),"p95_ns":times[ranks-1],
                   "p95_censored":sum(map(timely,mine))<ranks,
                   "invalid":sum(r["invalid_sha256"] is not None for r in mine),
                   "errors":sum(r["error_type"] is not None or r["status"] in ("ERROR","INVALID") for r in mine),
                   "false_infeasible":sum(r["status"]=="INFEASIBLE" for r in mine),
                   "statuses":dict(sorted(Counter(r["status"] for r in mine).items()))}
    clean = all(not any(s[k] for k in ("invalid","errors","false_infeasible")) for s in arms.values())
    available = {a:bool(ready.get(a)) and all(s["warmup_score"]==0 and s["warmup_ns"]<=2_000_000_000 for s in ready[a]) for a in ARMS}
    baselines = [arms[a] for a in ARMS[1:]]
    fastest = min(s["p95_ns"] for s in baselines)
    observed = any(s["verified"] for s in baselines)
    full = arms["shift"]["verified"]==arms["shift"]["requests"]
    speed = 4*arms["shift"]["p95_ns"]<=3*fastest and arms["shift"]["p95_ns"]<fastest
    gate = clean and all(available.values()) and full and speed
    censored = all(s["p95_censored"] for s in baselines)
    stats = [r["native_metrics"] for r in rows if r.get("native_metrics") is not None and r["arm"]=="shift"]
    peak = max((m["arena_used_bytes"]+m["ffi_buffer_bytes"] for m in stats),default=None)
    return {"arms":arms,"groups":{"Bradford":{"requests":arms["shift"]["requests"],"physical_networks":1,
            "p95_ns":{a:m["p95_ns"] for a,m in arms.items()},"timely_verified":{a:m["verified"] for a,m in arms.items()}}},
            "shift_peak_used_c_arena_plus_ffi_bytes":peak,"shift_metrics_reported":len(stats),
            "available":available,"clean":clean,"all_shift_timely":full,"any_baseline_primary_verified":observed,
            "all_baseline_p95_censored":censored,
            "fastest_controls":[a for a in ARMS[1:] if arms[a]["p95_ns"]==fastest],
            "comparison":"failed" if not gate else ("censored_lower_bound" if censored else "observed_comparative"),
            "gate":gate}


def verdict(results):
    gates = [r["gate"] for r in results]
    passed = len(gates)==2 and all(gates)
    label = "failed" if not passed else (
        "censored_lower_bound" if any(r["all_baseline_p95_censored"] for r in results) else "observed_comparative")
    return {"run_gates":gates,"pass_types":[r["comparison"] for r in results],"qualified_on_one_network":passed,"comparison":label}


def new_starts_consistent(starts):
    if set(starts)!=set(ARMS):
        raise ValueError("Missing arm startup")
    warm,oracle = synthetic()
    raw_hash = digest(canonical(model.solver_input(warm)))
    # The tiny fixture has four channels at each endpoint; its answer identity
    # is independently checkable in a fresh runtime without a private witness.
    from itertools import product
    valid_hashes = set()
    for answer in product(*warm["domains"]):
        try:
            model.check(warm,answer)
            oracle.verify(answer)
            valid_hashes.add(digest(canonical(answer)))
        except ValueError:
            pass
    for a,runs in starts.items():
        if not runs:
            raise ValueError("Unavailable solver")
        for r in runs:
            expected = {"kind","init_ns","build","jvm","cold_ready_ns","warmup_ns","warmup_score","warmup_witness_sha256",
                        "warmup_payload_sha256","caller_ready_ns"}
            if set(r)!=expected or r["kind"]!="ready":
                raise ValueError("Unexpected public readiness fields")
            if (r["warmup_witness_sha256"] not in valid_hashes or r["warmup_payload_sha256"]!=raw_hash or
                    not 0<r["warmup_ns"]<=2_000_000_000 or r["warmup_score"]!=0 or r["cold_ready_ns"]<=0):
                raise ValueError("Synthetic warmup failed replay")
            if a=="shift" and (not r["build"] or len(r["build"]["binary_sha256"])!=64):
                raise ValueError("Missing native build identity")
            if a=="shift" and (set(r["build"])!={"binary_sha256","flags"} or r["jvm"] is not None):
                raise ValueError("Unexpected native readiness fields")
            if a in ("cp_sat","sat_order") and (r["build"] is not None or r["jvm"] is not None):
                raise ValueError("Unexpected Python readiness fields")
            if a=="choco" and (not r["jvm"] or r["jvm"]["jvm_flags"]!=r["build"]["jvm_flags"] or
                               any(len(r["build"][k])!=64 for k in ("jar_sha256","jdk_sha256","class_sha256"))):
                raise ValueError("Missing Choco runtime identity")
            if a=="choco" and (set(r["jvm"])!={"pid","startup_ns","jvm_flags"} or set(r["build"])!={
                    "java","jar","classes","jdk_sha256","jar_sha256","java_source_sha256","jvm_flags","javac_flags",
                    "class_sha256","compiler","runtime","setpriv","setpriv_version"}):
                raise ValueError("Unexpected Choco readiness fields")


def validate_row(row,case,oracle,private,budget):
    public_row(row)
    raw = canonical(model.solver_input(case))
    if row["payload_sha256"]!=digest(raw) or row["payload_bytes"]!=len(raw):
        raise ValueError("Input changed")
    if row["budget_ns"]!=budget or min(row["returned_ns"],row["cleanup_ns"])<0:
        raise ValueError("Clock changed")
    sent = row["request_sent_ns"]
    if sent is not None and not 0<=sent<=row["returned_ns"]:
        raise ValueError("Request delivery clock changed")
    if row["witness_sha256"]:
        ch = private.load(row["witness_sha256"])
        if model.check(case,ch)!=0 or oracle.verify(ch)!=0 or row["score"]!=0:
            raise ValueError("Witness failed original-source replay")
        times = [row[k] for k in ("request_sent_ns","first_candidate_ns","normalized_end_ns","verified_ns","returned_ns")]
        if times!=sorted(times):
            raise ValueError("Witness clock changed")
    elif any(row[k] is not None for k in ("score","verified_ns","normalized_end_ns","first_candidate_ns")):
        raise ValueError("Evidence without private witness")
    for late in row["late"]:
        ch = private.load(late["witness_sha256"])
        if model.check(case,ch)!=0 or oracle.verify(ch)!=0 or not row["returned_ns"]<=late["received_ns"]<=late["verified_ns"]:
            raise ValueError("Late witness failed replay")
    if row["invalid_sha256"]:
        ch = private.load(row["invalid_sha256"])
        try:
            model.check(case,ch)
            oracle.verify(ch)
        except (ValueError,TypeError,IndexError):
            pass
        else:
            raise ValueError("Claimed invalid witness is valid")
    stats = row["native_metrics"]
    if row["arm"]=="shift" and row["status"] not in ("INTERRUPTED","ERROR","DELIVERY_TIMEOUT"):
        if (not stats or stats["workspace_limit_bytes"]!=64*1024*1024 or
                not 0<=stats["arena_used_bytes"]<=stats["arena_limit_bytes"] or
                not 0<=stats["ffi_buffer_bytes"]<=stats["workspace_limit_bytes"]-stats["arena_limit_bytes"]):
            raise ValueError("Invalid Shift memory receipt")


def run(out,cache,private):
    if out.exists():
        raise FileExistsError(out)
    spec = read(PROTOCOL)
    cat = catalog()
    pins = sources()
    if spec["arms"]!=list(ARMS) or spec["split"]!="confirmation":
        raise ValueError("Frozen protocol differs")
    schedules = [order(cat,s,i==1) for i,s in enumerate(spec["seeds"])]
    setup = {"protocol":spec,"sources":pins,"catalog":cat,"schedules":schedules,"dependencies":shared.dependencies(),
             "host":{"platform":platform.platform(),"python":platform.python_version(),"affinity":sorted(os.sched_getaffinity(0)),
                     "cpu":next((x.partition(":")[2].strip() for x in Path("/proc/cpuinfo").read_text().splitlines() if x.startswith("model name")),""),
                     "compiler":subprocess.check_output(["cc","--version"],text=True).splitlines()[0]}}
    out.mkdir(parents=True)
    shared.source_archive(out/"sources.tar.gz",pins)
    write(out/"setup.json",setup)
    results = []
    for i,schedule in enumerate(schedules,1):
        services = {}
        try:
            for a in ARMS:
                services[a] = Service(a)
            rows = []
            previous = None
            for key,a in schedule:
                if previous!=key:
                    case,oracle = load_case(key,cache)
                    previous = key
                service = services[a]
                began = clock()
                reply = service.trial(case,oracle,spec["deadline_ns"],began)
                reply.row["returned_ns"] = clock()-began
                row = reply.row
                if row["payload_bytes"]!=cat[key]["payload_bytes"]:
                    raise ValueError("Paid payload differs from published census")
                rows.append(row)
                service.settle(reply,private)
                if len(rows)%4==0:
                    print(f"Pass {i}, completed {len(rows)}/{len(schedule)} caller trials",flush=True)
            ready = {a:s.starts for a,s in services.items()}
            new_starts_consistent(ready)
            result = summarize(rows,ready)
            write(out/f"run-{i}.json",{"rows":rows,"starts":ready,"summary":result})
            results.append(result)
        finally:
            for s in services.values():
                s.close()
    if sources()!=pins:
        raise ValueError("Measured sources changed")
    write(out/"verdict.json",verdict(results))
    manifest = {p.name:digest(p.read_bytes()) for p in sorted(out.iterdir())}
    write(out/"manifest.json",manifest)
    (out/"manifest.sha256").write_text(digest(canonical(manifest))+"\n")
    replay(out,cache,private)


def replay(out,cache,private,expected=None):
    manifest = read(out/"manifest.json")
    sha = digest((out/"manifest.json").read_bytes())
    files = {"sources.tar.gz","setup.json","run-1.json","run-2.json","verdict.json"}
    if (sha!=(out/"manifest.sha256").read_text().strip() or expected is not None and expected!=sha
        or set(manifest)!=files or {f.name for f in out.iterdir()}!=files|{"manifest.sha256","manifest.json"}
        or any(digest((out/k).read_bytes())!=v for k,v in manifest.items())):
        raise ValueError("Artifact inventory or digest changed")
    setup = read(out/"setup.json")
    spec,cat,pins = read(PROTOCOL),catalog(),sources()
    if set(setup)!={"protocol","sources","catalog","schedules","dependencies","host"} or set(setup["host"])!={
            "platform","python","affinity","cpu","compiler"}:
        raise ValueError("Unexpected public setup fields")
    shared.verify_archive(out/"sources.tar.gz",pins)
    schedules = [order(cat,s,i==1) for i,s in enumerate(spec["seeds"])]
    if setup["protocol"]!=spec or setup["sources"]!=pins or setup["catalog"]!=cat or setup["schedules"]!=schedules:
        raise ValueError("Source, population or schedule changed")
    results = []
    for i,schedule in enumerate(schedules,1):
        d = read(out/f"run-{i}.json")
        if set(d)!={"rows","starts","summary"}:
            raise ValueError("Unexpected public evidence fields")
        new_starts_consistent(d["starts"])
        previous = None
        for row,(key,arm) in zip(d["rows"],schedule,strict=True):
            if (row["case_id"],row["arm"])!=(key,arm):
                raise ValueError("Case or arm changed")
            if previous!=key:
                case,oracle = load_case(key,cache)
                previous = key
            validate_row(row,case,oracle,private,spec["deadline_ns"])
        rebuilt = summarize(d["rows"],d["starts"])
        if d["summary"]!=rebuilt:
            raise ValueError("Summary changed")
        results.append(rebuilt)
    if read(out/"verdict.json")!=verdict(results):
        raise ValueError("Verdict changed")
    print(json.dumps({"manifest_sha256":sha,**verdict(results)}),flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("run","replay"))
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--cache",type=Path,default=data.DEFAULT_CACHE)
    parser.add_argument("--witness-cache",type=Path,default=data.DEFAULT_CACHE/"private-qualification-witnesses")
    parser.add_argument("--expected-sha256")
    parser.add_argument("--expected-sources-sha256",help="Published canonical source inventory hash required for a confirmation run")
    args = parser.parse_args()
    paths_disjoint(args.out,args.cache,args.witness_cache)
    private = PrivateWitnesses(args.witness_cache)
    if args.action=="run":
        if args.expected_sources_sha256!=digest(canonical(sources())):
            parser.error("Supply the published matching --expected-sources-sha256 before opening the reserved population")
        run(args.out,args.cache,private)
    else:
        replay(args.out,args.cache,private,args.expected_sha256)


if __name__=="__main__":
    main()
