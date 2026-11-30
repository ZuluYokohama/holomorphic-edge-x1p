"""Four Siemens development cases only, with private pre-threshold diagnostic incumbents."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
from tempfile import NamedTemporaryFile
from time import monotonic_ns

from experiments.frequency_cost259 import weighted
from . import engine

ROOT = Path(__file__).resolve().parents[2]
BUDGET_NS = 10_000_000_000


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def run(archive, output, private):
    if output.exists() or private.exists() or private.resolve().is_relative_to(ROOT):
        raise ValueError("Choose a new report path and a new private directory outside the source tree")
    with tarfile.open(archive,"r:gz") as source:
        pins={member.name:sha(source.extractfile(member).read()) for member in source if member.isfile()}
    def verify_files():
        if any(sha((ROOT/name).read_bytes())!=pin for name,pin in pins.items()):
            raise ValueError("Source files differ from frozen archive")
    verify_files()
    private.mkdir(mode=0o700)
    binary=Path(engine.prepare())
    compiler=shutil.which("cc")
    previous=json.loads((ROOT/"experiments/frequency_weighted/development-probe-v2.json").read_text())
    old={r["id"]:r for r in previous["rows"]}
    rows=[]
    for case,oracle in weighted.build_cases(split="development"):
        request=weighted.solver_input(case)
        wire=canonical(request)
        digest=sha(wire)
        prior=old[case["id"]]
        if prior["payload_sha256"]!=digest or prior["budget_ns"]!=BUDGET_NS or prior["quality_budget"]!=case["budget"]:
            raise ValueError("Changed development request")
        size=len(wire)
        del wire
        plans=[]
        start=monotonic_ns()
        status=engine.solve(request,start+BUDGET_NS,plans.append)
        returned=monotonic_ns()-start
        compliant=None
        if plans:
            if len(plans)!=1 or status!="FEASIBLE": raise ValueError("Unexpected publication")
            compliant=weighted.check(case,plans[0])
            if oracle.verify(plans[0])!=compliant: raise ValueError("Independent quality check disagrees")
        checked=monotonic_ns()-start
        stats=engine.last_metrics()
        best=engine.last_plan()
        incumbent=None
        if best is not None:
            original_raw, original_filtered=oracle.source_costs(best)
            # The shadow check uses the exact all-coefficient bound only to
            # compare raw-source and compiled costs for an over-target plan.
            ceiling=sum(co+adj for _,_,co,adj in request["costs"])
            if weighted.check({**request,"budget":ceiling},best)!=original_filtered:
                raise ValueError("Unpublished candidate differs under original source")
            if ((stats["best_cost_hi"]<<64)+stats["best_cost_lo"])!=original_filtered:
                raise ValueError("Incremental score differs from original source")
            record=canonical({"id":case["id"],"payload_sha256":digest,"channels":best})
            with os.fdopen(os.open(private/(case["id"]+".json"),os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),"wb") as side:
                side.write(record)
            incumbent=dict(filtered_units=original_filtered,raw_units=original_raw,raw_scale=oracle.raw_scale,
                           filtered_scale=oracle.scale,filtered_above_budget_units=original_filtered-case["budget"],
                           private_receipt_sha256=sha(record))
        rows.append(dict(id=case["id"],status=status,budget_ns=BUDGET_NS,quality_budget=case["budget"],
                         payload_sha256=digest,payload_bytes=size,solve_return_ns=returned,
                         verified_return_ns=checked if compliant is not None else None,
                         on_time_verified=compliant is not None and checked<=BUDGET_NS,
                         publication_score=compliant,diagnostic_incumbent=incumbent,metrics=stats))
        print(case["id"],status,incumbent and incumbent["filtered_units"],"target",case["budget"],flush=True)
    verify_files()
    if tuple(row["id"] for row in rows)!=weighted.DEVELOPMENT: raise ValueError("Incomplete development roster")
    report=dict(scope="Siemens development only. In-process 10-second diagnostics; cold full service and control comparison unmeasured.",
                sources=pins,source_archive_sha256=sha(archive.read_bytes()),binary_sha256=sha(binary.read_bytes()),
                compiler=subprocess.check_output([compiler,"--version"],text=True).splitlines()[0],
                compiler_flags=engine.FLAGS,platform=platform.platform(),python=platform.python_version(),rows=rows)
    with NamedTemporaryFile(mode="w",dir=output.parent,delete=False) as stream:
        json.dump(report,stream,sort_keys=True,indent=2)
        stream.write("\n")
        tmp=Path(stream.name)
    try:
        os.link(tmp,output)
    finally:
        tmp.unlink()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ("archive","output","private"):
        parser.add_argument("--"+field,required=True,type=Path)
    a=parser.parse_args()
    run(a.archive,a.output,a.private)
