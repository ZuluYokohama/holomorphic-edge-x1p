#!/usr/bin/env python3
"""Calibrate the fixed corpus, interrupt live slot 385, and resume the paired study."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from jovin.evidence import LedgerChain, anchored_append, recover_append, sha256_file
from jovin.gate3_stats import summarize
from jovin.oversight import save
from jovin.qualification import context, guarded, hashes, read, require, verify_curve

CORPUS = ROOT/"fixtures/gate3"
MANIFEST = CORPUS/"manifest.json"
from jovin.telemetry import Monitor, gpu_joules, number, RAPL


def schedule(cases):
    jobs = []
    for i, case in enumerate(cases):
        seed = str(case["seed"])
        for j, budget in enumerate((10000,30000)):
            shift = (i+j) % 4
            for arm in ("ABCD"*2)[shift:shift+4]:
                jobs.append({"slot":len(jobs)+1,"case":case["id"],"family":case["family"],
                             "tier":case["tier"],"seed":seed,"arm":arm,"budget_ms":budget})
    return jobs


def measure(samples):
    vals = [p["package_uj"] for p in samples]
    if any(v is None for v in vals):
        return None,"CPU package RAPL unreadable"
    limit = number(RAPL/"max_energy_range_uj")
    if any(b<a for a,b in zip(vals,vals[1:])) and not limit: return None,"counter wrap range unavailable"
    energy = sum(b-a if b>=a else limit-a+b for a,b in zip(vals,vals[1:]))
    return (energy/1e6,"measured CPU package only") if energy else (None,"stale counter")


def execute(job,directory,interrupt=False):
    directory.mkdir(parents=True)
    incident = directory/"incidents"
    instance = CORPUS/(job["case"]+".wcnf")
    cmd = [ROOT/"build/hx1p_gate3",instance,job["arm"],str(job["budget_ms"]),job["seed"],
           ROOT/"kernels/hx1p_gate3_adreno.cl","f16c_fp32",ROOT/"build/hhx_wcnf_verify",incident]
    env = dict(os.environ)
    env.pop("HHX_INTERRUPT_CHECKPOINT",None)
    if interrupt: env["HHX_INTERRUPT_CHECKPOINT"]="1"
    monitor = Monitor()
    samples = [monitor.sample()]
    with (directory/"stdout.log").open("w") as stdout, (directory/"stderr.log").open("w") as stderr:
        proc = subprocess.Popen(cmd,stdout=stdout,stderr=stderr,start_new_session=True,env=env)
        try:
            deadline = time.monotonic()+job["budget_ms"]/1000+60
            while proc.poll() is None:
                if interrupt:
                    status = Path(f"/proc/{proc.pid}/status")
                    if status.exists() and any(l.startswith("State:") and "(stopped)" in l for l in status.read_text().splitlines()):
                        os.killpg(proc.pid,signal.SIGTERM)
                        os.killpg(proc.pid,signal.SIGCONT)
                        proc.wait(timeout=5)
                        require(proc.returncode==-signal.SIGTERM,"Checkpoint termination not observed")
                        save(directory/"interrupt.json",{"pid":proc.pid,"slot":job["slot"],"returncode":proc.returncode})
                        monitor.close()
                        return
                require(time.monotonic()<deadline,"Native trial exceeded watchdog")
                try: proc.wait(timeout=0.05 if interrupt else 0.5)
                except subprocess.TimeoutExpired: pass
                samples.append(monitor.sample())
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGKILL)
                proc.wait()
    require(not interrupt,"Native coordinator exited before checkpoint")
    samples.append(monitor.sample())
    monitor.close()
    save(directory/"sensors.json",samples)
    require(all(s["ac"] == 1 for s in samples),"AC continuity lost or unreadable")
    require(proc.returncode==0,f"Native trial failed, see {directory}")
    result = read(directory/"stdout.log")
    require(result["passed"] and all(str(result[k])==str(job[k]) for k in ("arm","seed","budget_ms")),"Native job mismatch")
    verify_curve(result,incident,instance)
    cpu_energy, cpu_reason = measure(samples)
    energy, reason = gpu_joules(samples)
    capture = {"job":job,"argv":list(map(str,cmd)),"result":result,"energy_j":energy,"energy_reason":reason,
               "sensor_scope":"NVIDIA board power sampled over trial wall time",
               "cpu_package_j":cpu_energy,"cpu_energy_reason":cpu_reason,
               "evidence":hashes(directory)}
    save(directory/"capture.json",capture)


def calibration(out,cases):
    directory = out/"calibration"
    # A partially written calibration has no authority. Preserve that attempt and run again.
    if directory.exists():
        directory.rename(out/("incomplete-calibration-"+str(time.time_ns())))
    for case in cases:
        instance = CORPUS/case["file"]
        require(sha256_file(instance)==case["sha256"] and sha256_file(CORPUS/case["plant_file"])==case["plant_sha256"],
                "Corpus identity mismatch")
        job = {"case":case["id"],"seed":str(case["seed"]),"arm":"A","budget_ms":30000}
        execute(job,directory/case["id"])
    return hashes(directory)


def trial_ledger(out):
    tag,state = context(out.parent)
    recover_append(out/"trials.jsonl",state/"trials-head.json")
    return LedgerChain(out/"trials.jsonl",(state/"key").read_bytes()),tag,state


def record(out, ledger, tag, state, event):
    anchored_append(ledger,tag,event,state/"trials-head.json")


def reconcile(out, *, deep=False):
    ledger, tag, state = trial_ledger(out)
    ok, seq, head = ledger.verify_all()
    require(ok and read(state/"trials-head.json")=={"sequence":seq,"head":head},"Trial ledger head mismatch")
    rows = [json.loads(l)["body"] for l in ledger.path.read_text().splitlines()]
    require(all(r["study"]==tag for r in rows),"Trial identity mismatch")
    events = [r["event"] for r in rows]
    frozen = read(out/"study.json")
    jobs = frozen["jobs"]
    cases = read(MANIFEST)["cases"]
    require(len(jobs)==768 and jobs==schedule(cases) and len({c["id"] for c in cases})==96,"Frozen schedule mismatch")
    require(events and events[0]=={"kind":"freeze","study":sha256_file(out/"study.json")},"Study seal mismatch")
    require(frozen["calibration"]==hashes(out/"calibration"),"Calibration receipts changed")
    attempts = Counter()
    commits = {}
    interrupted = set()
    active = None
    for event in events[1:]:
        slot, attempt = event["slot"], event["attempt"]
        require(1<=slot<=768 and slot not in commits and slot==len(commits)+1,"Duplicate or out-of-order slot")
        d = out/"trials"/f"{slot:03d}-{attempt:02d}"
        if event["kind"]=="started":
            require(active is None and attempt==attempts[slot]+1,"Invalid attempt")
            attempts[slot]=attempt
            active=(slot,attempt)
            continue
        require(active==(slot,attempt),"Unmatched trial event")
        active=None
        if event["kind"]=="committed":
            require(sha256_file(d/"capture.json")==event["capture"],"Altered capture")
            cap=read(d/"capture.json")
            require(cap["job"]==jobs[slot-1] and cap["result"]["passed"],"Committed job mismatch")
            actual=hashes(d)
            actual.pop("capture.json")
            require(actual==cap["evidence"],"Trial evidence mismatch")
            if deep: verify_curve(cap["result"],d/"incidents",CORPUS/(cap["job"]["case"]+".wcnf"))
            commits[slot]=cap
        elif event["kind"]=="interrupted":
            require(slot==385 and read(d/"interrupt.json")["returncode"]==-signal.SIGTERM and
                    sha256_file(d/"interrupt.json")==event["receipt"],"Invalid interruption evidence")
            interrupted.add(slot)
        else: require(event["kind"]=="abandoned","Unknown trial event")
    return ledger,tag,state,jobs,attempts,commits,interrupted,active


def summarize_study(out,deep=False):
    ledger,_,_,jobs,_,commits,interrupted,active = reconcile(out,deep=deep)
    require(len(commits)==len(jobs) and active is None and interrupted=={385},"Study incomplete")
    rows=[]
    for cap in commits.values():
        r=cap["result"]
        rows.append({**cap["job"],"frequency":r["frequency"],"curve":r["curve"],"full_duration":not r["closed"],
                     "energy_j":cap["energy_j"],"energy_reason":cap["energy_reason"]})
    return {"passed":True,"committed":len(rows),"ledger_head":ledger.head,"interrupted_slots":sorted(interrupted),
            "energy_scope":"NVIDIA GPU board only, trapezoidal estimate from NVML; CPU package observations separate","statistics":summarize(rows)}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,default=ROOT/"mission_lab/latest/gate3")
    out=p.parse_args().out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    trial_ledger(out)  # Finish a pending freeze before deciding to recalibrate.
    if not (out/"trials.jsonl").exists():
        cases=read(MANIFEST)["cases"]
        require(len(cases)==96,"Expected 96 instances")
        calibrated=calibration(out,cases)
        save(out/"study.json",{"jobs":schedule(cases),"calibration":calibrated})
        ledger,tag,state=trial_ledger(out)
        record(out,ledger,tag,state,{"kind":"freeze","study":sha256_file(out/"study.json")})
    ledger,tag,state,jobs,attempts,commits,interrupted,active=reconcile(out)
    if active:
        record(out,ledger,tag,state,{"kind":"abandoned","slot":active[0],"attempt":active[1]})
    for job in jobs:
        slot=job["slot"]
        if slot in commits: continue
        attempt=attempts[slot]+1
        d=out/"trials"/f"{slot:03d}-{attempt:02d}"
        base={"slot":slot,"attempt":attempt}
        record(out,ledger,tag,state,{"kind":"started",**base})
        if slot==385 and slot not in interrupted:
            execute(job,d,interrupt=True)
            record(out,ledger,tag,state,{"kind":"interrupted","receipt":sha256_file(d/"interrupt.json"),**base})
            return 75
        execute(job,d)
        record(out,ledger,tag,state,{"kind":"committed","capture":sha256_file(d/"capture.json"),**base})
    save(out/"verdict.json",summarize_study(out))
    return 0


if __name__=="__main__":
    raise SystemExit(guarded(3,main))
