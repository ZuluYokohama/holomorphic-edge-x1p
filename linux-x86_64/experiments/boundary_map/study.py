"""Execute or replay the local-to-global operator study on its qualified Linux host."""
import argparse
import ast
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0,str(ROOT))
os.environ["OPENBLAS_NUM_THREADS"] = "1"
from evaluate import numeric_results, pair_schedule, paired_results
from jovin.evidence import sha256_file
from jovin.oversight import mission, save, tracked
from jovin.qualification import append, context, events, hashes, lock, read, require

BASE = ROOT / "mission_lab/gtx1060-production"
PROTOCOL = read(HERE / "protocol.json")
CASES = read(ROOT/"fixtures/gate3/manifest.json")["cases"]
POLICY = ["inventory","numeric","paired","verdict"]


def baseline():
    with lock(BASE):
        rows = events(BASE)
        require(len(rows) == 5 and [e["gate"] for e in rows[1:]] == list(range(4)) and
                all(e["passed"] for e in rows[1:]), "Missing qualified predecessor")
        require(rows[0]["artifacts"] == hashes(BASE/"setup") and
                read(BASE/"setup/inputs.json") == tracked(), "Frozen inputs changed")
        verdict = sha256_file(BASE/"gate3/verdict.json")
        require(rows[-1]["artifacts"]["verdict.json"] == verdict, "Frozen verdict changed")
        tag, state = context(BASE)
        return {"run_id":tag,"anchor":read(state/"head.json"),"verdict_sha256":verdict}


def inputs():
    sources = ["Makefile","map.h","map.c","probe.c","rational.cl","worker.inc","generate.py",
               "evaluate.py","study.py","protocol.json","build/legacy.c","build/coordinator.c",
               "build/probe","build/map.o","build/arm_d"]
    return {s:sha256_file(HERE/s) for s in sources}


def inventory():
    clang = shutil.which("clang-18") or str(ROOT/".deps/ubuntu/usr/bin/clang-18")
    trees = {}
    for path in ["map.h","map.c","probe.c","build/legacy.c","build/coordinator.c","rational.cl",
                 "study.py","evaluate.py","generate.py"]:
        if path.endswith(".py"):
            dump = ast.dump(ast.parse((HERE/path).read_text())).encode()
        else:
            flags = ["-x","cl","-cl-std=CL1.2"] if path.endswith(".cl") else [
                "-x","c","-std=c11","-mavx2","-ffp-contract=off","-DHX1P_GATE3=1",
                '-DBM_KERNEL="'+str(HERE/"rational.cl")+'"',"-I.","-I../../include","-I../../.deps/ubuntu/usr/include"]
            dump = subprocess.check_output([clang,*flags,"-Xclang","-ast-dump","-fsyntax-only",path],cwd=HERE)
            dump = re.sub(rb"\b0x[0-9a-fA-F]+\b", b"PTR", dump)
        trees[path] = hashlib.sha256(dump).hexdigest()
    return {"compiler":subprocess.check_output([clang,"--version"],text=True).splitlines()[0],
            "trees":trees,"worker_ast_in":"build/coordinator.c",
            "inherited_jovin_controls":read(BASE/"setup/ast.json")["jovin_controls"]}


def start(out):
    # Each run has its own evidence and key. The existing baseline is immutable.
    previous = baseline()
    require(PROTOCOL["order"] == POLICY, "Protocol/control graph mismatch")
    out.mkdir(parents=True,exist_ok=False)
    setup = out/"setup"
    setup.mkdir()
    tag = "hhx-"+uuid.uuid4().hex
    state = ROOT/".state"/tag
    state.mkdir(mode=0o700)
    key = state/"key"
    with os.fdopen(os.open(key,os.O_WRONLY|os.O_EXCL|os.O_CREAT,0o600),"wb") as stream:
        stream.write(secrets.token_bytes(32))
    save(state/"location.json",str(out))
    save(setup/"identity.json",{"run_id":tag,"baseline":previous,"control_graph":POLICY})
    # Build isolated outputs with the original linked objects as read-only inputs.
    build = subprocess.check_output(["make","-B","all"],cwd=HERE,text=True)
    save(setup/"build.json",{"actual_commands":build.splitlines(),
                             "gcc":subprocess.check_output(["gcc","--version"],text=True).splitlines()[0]})
    save(setup/"inputs.json",inputs())
    save(setup/"ast.json",inventory())
    save(setup/"hardware.json",{"kernel":platform.release(),"cpu":next(l.split(":",1)[1].strip()
         for l in Path("/proc/cpuinfo").read_text().splitlines() if l.startswith("model name")),
         "nvidia":subprocess.check_output(["nvidia-smi","--query-gpu=name,driver_version,memory.total",
                                          "--format=csv"],text=True).strip(),
         "affinity":sorted(os.sched_getaffinity(0))})
    mission(setup,key,tag)
    with lock(out):
        append(out,{"stage":"inventory","artifacts":hashes(setup)})


def audit_prefix(out):
    receipts = events(out)
    require(0 < len(receipts) <= len(POLICY), "Invalid receipt count")
    for i, row in enumerate(receipts):
        stage = POLICY[i]
        directory = out/("setup" if i==0 else stage)
        require(row == {"stage":stage,"artifacts":hashes(directory)}, f"{stage} evidence mismatch")
    require(read(out/"setup/identity.json")["baseline"] == baseline(), "Predecessor identity changed")
    require(read(out/"setup/inputs.json") == inputs(), "Operator inputs changed")
    return len(receipts)


def numeric(directory):
    files = [ROOT/c["path"] for c in CASES]
    for limit, variants in PROTOCOL["numeric"]["variants"].items():
        for variant in variants:
            with (directory/f"{limit}-{variant}.jsonl").open("wb") as sink:
                subprocess.run([HERE/"build/probe",variant,limit,str(PROTOCOL["numeric"]["repetitions"]),
                                *files],stdout=sink,check=True,cwd=HERE)


def check_numeric(directory):
    raw = [json.loads(line) for f in sorted(directory.glob("*.jsonl")) for line in f.read_bytes().splitlines()]
    return numeric_results(raw,CASES,PROTOCOL["numeric"],ROOT)


def paired(directory):
    cfg = PROTOCOL["paired"]
    for slot, case, variant, _ in pair_schedule(CASES,cfg):
        folder = directory/slot
        folder.mkdir()
        command = [ROOT/"build/hx1p_gate3" if variant=="f16c_fp32" else HERE/"build/arm_d",
                   ROOT/case["path"],"D",str(cfg["budget_ms"]),case["seed"],ROOT/"kernels/hx1p_gate3_adreno.cl",
                   variant,ROOT/"build/hhx_wcnf_verify",folder/"witnesses"]
        then = time.monotonic_ns()
        p = subprocess.run(command,capture_output=True,text=True,cwd=ROOT,timeout=30)
        wall = time.monotonic_ns()-then
        if p.returncode:
            raise RuntimeError(f"{slot} failed: {p.stderr} {p.stdout}")
        save(folder/"run.json",{"native":json.loads(p.stdout),"wall_ns":wall,
                               "exit_code":p.returncode,"stderr":p.stderr})


def check_paired(directory):
    return paired_results(directory,CASES,PROTOCOL["paired"],ROOT)


def commit(out,stage,work):
    # Interrupted output is never counted. Commit only complete, checked stages.
    with tempfile.TemporaryDirectory(dir=out,prefix=".work-") as tmp:
        target = Path(tmp)/stage
        target.mkdir()
        work(target)
        if (out/stage).exists():
            require(hashes(target)==hashes(out/stage), "Unjournaled stage differs; use a fresh run directory")
        else:
            os.rename(target,out/stage)
    append(out,{"stage":stage,"artifacts":hashes(out/stage)})


def execute(out):
    count = audit_prefix(out)
    if count == 1:
        def numeric_stage(folder):
            numeric(folder)
            save(folder/"summary.json",check_numeric(folder))
        commit(out,"numeric",numeric_stage)
        count += 1
    if count == 2:
        def paired_stage(folder):
            paired(folder)
            check_paired(folder)
        commit(out,"paired",paired_stage)
        count += 1
    if count == 3:
        commit(out,"verdict",lambda d: save(d/"results.json",{
            "numeric":read(out/"numeric/summary.json"),"paired":check_paired(out/"paired")}))


def replay(out):
    require(audit_prefix(out)==4, "Incomplete study")
    tag, state = context(out)
    mission(out/"setup",state/"key",tag,replay=True)
    result = {"numeric":check_numeric(out/"numeric"),"paired":check_paired(out/"paired")}
    require(result["numeric"] == read(out/"numeric/summary.json") and
            result == read(out/"verdict/results.json"), "Replayed statistics differ")
    print(json.dumps({"study":tag,"authenticated_stages":4,"solves":result["numeric"]["solves"],
                      "trials":result["paired"]["trials"],"verified_points":result["paired"]["verified_curve_points"]}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action",choices=["run","replay"])
    parser.add_argument("--out",type=Path,default=HERE/"results")
    args = parser.parse_args()
    out = args.out.resolve()
    if args.action == "run" and not out.exists():
        start(out)
    with lock(out):
        if args.action == "run":
            execute(out)
        replay(out)
