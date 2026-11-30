"""Paired engineering diagnostic on six already opened positive-interference requests."""
import argparse
from hashlib import sha256
import json
import multiprocessing
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
from time import monotonic_ns

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CASES = ("SIEMENS1", "SIEMENS2", "SIEMENS3", "SIEMENS4", "K", "SWISSCOM")
BUDGET_NS = 10_000_000_000
PRIOR = ("experiments/frequency_weighted_study/runs/siemens-development-v1/run-1.json",
         "experiments/frequency_repair_study/runs/independent-confirmation-v1/run-1.json")


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def digest(data):
    return sha256(data).hexdigest()


def worker(pipe):
    # The child loads solver code and an anonymous normalized request only.
    from . import engine
    try:
        binary=Path(engine.prepare())
        case=json.loads(pipe.recv_bytes())
        pipe.send(("ready",digest(binary.read_bytes())))
        enabled,deadline=pipe.recv()
        status=engine.solve(case,deadline,lambda plan: pipe.send(("candidate",plan)),enable_blocks=enabled)
        end=monotonic_ns()
        pipe.send(("done",status,end,engine.last_metrics(),engine.last_plan()))
    finally:
        pipe.close()


def trial(case,oracle,wire,enabled,folder):
    from experiments.frequency_cost259 import weighted
    ctx=multiprocessing.get_context("spawn")
    parent,child=ctx.Pipe()
    proc=ctx.Process(target=worker,args=(child,))
    proc.start()
    child.close()
    status="WORKER_ERROR"
    published=checked=elapsed=None
    stats={}
    best=None
    binary=None
    try:
        parent.send_bytes(wire)
        if not parent.poll(30):
            raise RuntimeError("Worker did not prepare the request")
        kind,binary=parent.recv()
        if kind!="ready":
            raise RuntimeError("Unexpected worker admission response")
        start=monotonic_ns()
        deadline=start+BUDGET_NS
        parent.send((enabled,deadline))
        # Late worker termination is observed separately from the qualified publication deadline.
        watchdog=deadline+5_000_000_000
        while True:
            if not parent.poll(max(0,(watchdog-monotonic_ns())/1e9)):
                status="WORKER_TIMEOUT"
                break
            msg=parent.recv()
            if msg[0]=="candidate":
                if published is not None:
                    raise ValueError("Multiple threshold publications")
                published=weighted.check(case,msg[1])
                if published!=oracle.verify(msg[1]):
                    raise ValueError("Normalized and original threshold scores differ")
                checked=monotonic_ns()-start
            elif msg[0]=="done":
                _,status,end,stats,best=msg
                elapsed=end-start
                if (status=="FEASIBLE")!=(published is not None):
                    raise ValueError("Publication/status mismatch")
                break
            else:
                raise ValueError("Unknown worker response")
    finally:
        parent.close()
        proc.join(1)
        if proc.is_alive():
            proc.kill()
            proc.join()
    incumbent=None
    if best is not None:
        raw,filtered=oracle.source_costs(best)
        ceiling=sum(co+adj for _,_,co,adj in case["costs"])
        if weighted.check({**case,"budget":ceiling},best)!=filtered or filtered!=(stats["best_cost_hi"]<<64 | stats["best_cost_lo"]):
            raise ValueError("Incumbent differs under the original source and normalized cost")
        mode="on" if enabled else "off"
        receipt=canonical({"case":case["id"],"mode":mode,"payload_sha256":digest(wire),"channels":best})
        dest=folder/(case["id"]+"-"+mode+".json")
        with os.fdopen(os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"wb") as saved:
            saved.write(receipt)
        incumbent={"filtered_units":filtered,"raw_units":raw,"excess_units":filtered-case["budget"],
                   "receipt_sha256":digest(receipt),"filtered_scale":oracle.scale,"raw_scale":oracle.raw_scale}
    return {"id":case["id"],"blocks_enabled":enabled,"payload_sha256":digest(wire),"payload_bytes":len(wire),
            "binary_sha256":binary,"budget_ns":BUDGET_NS,"quality_budget":case["budget"],"status":status,
            "solve_return_ns":elapsed,"verified_return_ns":checked,"published_filtered_units":published,
            "on_time_verified":checked is not None and checked<=BUDGET_NS,
            "diagnostic_incumbent":incumbent,"metrics":stats}


def run(archive,output,private):
    from experiments.frequency_cost259 import weighted
    if output.exists() or private.exists() or private.resolve().is_relative_to(ROOT):
        raise ValueError("Use a new report and a new private directory outside the source tree")
    with tarfile.open(archive,"r:gz") as tar:
        pins={m.name:digest(tar.extractfile(m).read()) for m in tar if m.isfile()}
    def check_pins():
        for name,expected in pins.items():
            if digest((ROOT/name).read_bytes())!=expected:
                raise ValueError(f"Source changed: {name}")
    check_pins()
    private.mkdir(mode=0o700)
    archived={}
    for path in PRIOR:
        for record in json.loads((ROOT/path).read_text())["rows"]:
            if record["arm"]=="weighted":
                archived[record["case_id"]]=(record["payload_bytes"],record["payload_sha256"])
    rows=[]
    for index,name in enumerate(CASES):
        case,oracle=weighted.load_case(name)
        wire=canonical(weighted.solver_input(case))
        if (len(wire),digest(wire))!=archived[name]:
            raise ValueError(f"Normalized case differs from archived request: {name}")
        for enabled in ((False,True) if index%2==0 else (True,False)):
            row=trial(case,oracle,wire,enabled,private)
            rows.append(row)
            incumbent=row["diagnostic_incumbent"]
            print(name,"on" if enabled else "off",row["status"],incumbent and incumbent["filtered_units"],flush=True)
    check_pins()
    if len(rows)!=12 or len({row["binary_sha256"] for row in rows})!=1:
        raise ValueError("Incomplete paired experiment or binary changed")
    counts={name:{"qualified":sum(r["on_time_verified"] for r in rows if r["blocks_enabled"]==state),"total":6}
            for name,state in (("disabled",False),("enabled",True))}
    result={"scope":"One 10-second observation per mode on six previously opened cases. Warm normalized requests in isolated workers. Input staging precedes the clock; source verification of a published plan is charged. Development diagnostic only.",
            "source_archive_sha256":digest(archive.read_bytes()),"sources":pins,"platform":platform.platform(),
            "compiler":subprocess.check_output([shutil.which("cc"),"--version"],text=True).splitlines()[0],
            "qualified":counts,"rows":rows}
    with output.open("x") as dest:
        json.dump(result,dest,indent=2,sort_keys=True)
        dest.write("\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("archive","output","private"):
        parser.add_argument("--"+name,type=Path,required=True)
    a=parser.parse_args()
    run(a.archive,a.output,a.private)
