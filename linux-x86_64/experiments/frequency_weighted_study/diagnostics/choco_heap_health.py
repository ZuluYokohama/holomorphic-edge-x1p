"""One Siemens-only JVM health pass; preserves the solver wire, deadlines and both verifiers."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from unittest.mock import patch

from experiments.frequency_weighted_study import choco, study

ORIGINAL_WORKER = study.worker
CASES = ("SIEMENS1", "SIEMENS2", "SIEMENS3", "SIEMENS4")
BUDGET_NS = 10_000_000_000


def diagnostic_worker(arm, pipe):
    """Keep raw Java stderr in temporary owner-local storage; export only named markers."""
    private = Path(os.environ["WEIGHTED_HEALTH_LOG"])
    java_stderr = private / f"stderr-{os.getpid()}"
    sequence = 0
    original_start, original_solve, original_close = choco.start, choco.solve, choco.close
    current = {}

    def start():
        popen = subprocess.Popen
        with java_stderr.open("ab") as file:
            def with_stderr(*args, **kwargs):
                return popen(*args, **kwargs, stderr=file)
            with patch.object(subprocess, "Popen", with_stderr):
                return original_start()

    def close():
        proc = choco.transport._process
        if proc is not None and current:
            error = sys.exc_info()[1]
            before = proc.poll()
            if isinstance(error, EOFError) and before is None:
                try:
                    before = proc.wait(timeout=.1)
                except subprocess.TimeoutExpired:
                    pass
            current.update(close_reason=type(error).__name__ if error else None, exit_code_before_cleanup=before)
        original_close()
        if proc is not None and current:
            current["exit_code_after_cleanup"] = proc.returncode

    def solve(case, deadline, publish):
        nonlocal sequence
        sequence += 1
        proc = choco.transport._process
        initial = java_stderr.stat().st_size
        current.update(java_pid=proc.pid, carriers=len(case["domains"]), exit_code_before_cleanup=None,
                       exit_code_after_cleanup=None, close_reason=None)
        try:
            return original_solve(case, deadline, publish)
        finally:
            with java_stderr.open("rb") as f:
                f.seek(initial)
                output = f.read()
            current.update(stderr_bytes=len(output), heap_oom=b"OutOfMemoryError" in output,
                           scalar_construction_in_stderr=b"IntLinCombFactory" in output)
            (private/f"event-{os.getpid()}-{sequence}.json").write_text(json.dumps(current))
            current.clear()

    with patch.object(choco,"start",start), patch.object(choco,"solve",solve), patch.object(choco,"close",close):
        ORIGINAL_WORKER(arm,pipe)


def current_rss(pid):
    try:
        values = {}
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith(("VmRSS:","VmHWM:")):
                k,v = line.split(":",1)
                values[k] = int(v.split()[0])
        return values
    except (ProcessLookupError,FileNotFoundError):
        return {}


def sample_stack(pid,java):
    # A thread sample only describes the instant observed. Raw stack text stays local.
    try:
        sampled = subprocess.run([str(Path(java).with_name("jcmd")),str(pid),"Thread.print"],capture_output=True,
                                 timeout=2.5,check=False)
        if sampled.returncode!=0:
            return "unavailable"
        main = sampled.stdout.decode(errors="replace").partition('"main"')[2].split('\n\n',1)[0]
        if any(x in main for x in ("IntLinCombFactory","FrequencyChoco.weightedBound","IIntConstraintFactory.scalar")):
            return "weighted_scalar_construction"
        if any(x in main for x in ("Solver.solve","search.loop","Solver.search","Solver.propagate")):
            return "constraint_solver"
        if any(x in main for x in ("reify","FrequencyChoco.solve","IVariableFactory","IIntConstraintFactory")):
            return "request_or_model_construction"
        return "unclassified"
    except (OSError,subprocess.TimeoutExpired):
        return "unavailable"


def observe(pid,java,stop,record):
    began = time.monotonic()
    while not stop.is_set():
        memory=current_rss(pid)
        record["sampled_peak_rss_kib"]=max(record["sampled_peak_rss_kib"],memory.get("VmRSS",0))
        record["process_lifetime_hwm_kib"]=max(record["process_lifetime_hwm_kib"],memory.get("VmHWM",0))
        if record["stack_sample"] is None and time.monotonic()-began>=4:
            record["stack_sample"]=sample_stack(pid,java)
        stop.wait(.05)


def pinset():
    pins = study.sources()
    path = Path(__file__).resolve()
    pins[str(path.relative_to(study.ROOT))] = study.digest(path.read_bytes())
    return dict(sorted(pins.items()))


def run(out,archive,cache,witnesses):
    if out.exists():
        raise FileExistsError(out)
    pins = pinset()
    study.shared.verify_archive(archive,pins)
    bundle = {"scope":"Siemens Choco health only, one pass; no comparative qualification.",
              "source_map_sha256":study.digest(study.canonical(pins)),"source_archive_sha256":study.digest(archive.read_bytes()),
              "order":list(CASES),"deadline_ns":BUDGET_NS,"stack_sample_after_seconds":4,"rows":[]}
    with TemporaryDirectory() as d, patch.dict(os.environ,{"WEIGHTED_HEALTH_LOG":d}), patch.object(study,"worker",diagnostic_worker):
        service=study.Service("choco")
        try:
            for key in CASES:
                case,oracle=study.model.load_case(key,cache)
                ready=service.starts[-1]
                pid=ready["jvm"]["pid"]
                actual=Path(f"/proc/{pid}/cmdline").read_bytes().decode().split(chr(0))
                heap=[x for x in actual if x.startswith("-Xmx")]
                if heap!=["-Xmx2g"] or heap[0] not in ready["jvm"]["jvm_flags"]:
                    raise ValueError("Unexpected live JVM heap")
                record={"actual_heap_flag":heap[0],"sampled_peak_rss_kib":0,"process_lifetime_hwm_kib":0,"stack_sample":None}
                stop=threading.Event()
                sampler=threading.Thread(target=observe,args=(pid,ready["build"]["java"],stop,record))
                sampler.start()
                try:
                    began=study.clock()
                    reply=service.trial(case,oracle,BUDGET_NS,began)
                    reply.row["returned_ns"]=study.clock()-began
                finally:
                    stop.set()
                    sampler.join()
                service.settle(reply,witnesses)
                study.validate_row(reply.row,case,oracle,witnesses,BUDGET_NS)
                matches=[]
                for path in Path(d).glob("event-*.json"):
                    event=json.loads(path.read_bytes())
                    if event["java_pid"]==pid and event["carriers"]==len(case["domains"]):
                        matches.append(event)
                if len(matches)>1:
                    raise ValueError("Ambiguous JVM health event")
                record["jvm_event"]=matches[0] if matches else None
                record["trial"]=reply.row
                bundle["rows"].append(record)
                print(key,reply.row["status"],reply.row["error_type"],record["sampled_peak_rss_kib"],flush=True)
            bundle["starts"]=service.starts
        finally:
            service.close()
    if pinset()!=pins:
        raise ValueError("Diagnostic sources changed")
    bundle["verified"]=sum(study.base.timely(r["trial"]) for r in bundle["rows"])
    bundle["errors"]=sum(r["trial"]["error_type"] is not None or r["trial"]["status"] in ("ERROR","INVALID") for r in bundle["rows"])
    bundle["observed_heap_ooms"]=sum(bool((r["jvm_event"] or {}).get("heap_oom")) for r in bundle["rows"])
    bundle["status_counts"]=dict(study.Counter(r["trial"]["status"] for r in bundle["rows"]))
    study.write(out,bundle)
    print("receipt_sha256",study.digest(out.read_bytes()),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--archive",required=True,type=Path)
    parser.add_argument("--cache",type=Path,default=study.data.DEFAULT_CACHE)
    parser.add_argument("--witness-cache",type=Path,default=study.data.DEFAULT_CACHE/"private-weighted-witnesses")
    a=parser.parse_args()
    study.base.paths_disjoint(a.out.parent,a.cache,a.witness_cache)
    run(a.out,a.archive,a.cache,study.base.PrivateWitnesses(a.witness_cache))


if __name__=="__main__":
    main()
