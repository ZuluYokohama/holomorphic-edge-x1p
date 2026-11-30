"""Re-evaluate the recorded paired requests and owner-private incumbents without solving."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import tarfile

from experiments.frequency_cost259 import weighted
from .development_probe import BUDGET_NS, CASES, PRIOR, ROOT, canonical


def check(condition, explanation):
    if not condition:
        raise ValueError(explanation)


def replay(archive, report, private):
    data=json.loads(report.read_text())
    check(sha256(archive.read_bytes()).hexdigest()==data["source_archive_sha256"],"Source archive mismatch")
    with tarfile.open(archive,"r:gz") as frozen:
        pins={m.name:sha256(frozen.extractfile(m).read()).hexdigest() for m in frozen if m.isfile()}
    check(pins==data["sources"],"Source digest map mismatch")
    check(all(sha256((ROOT/name).read_bytes()).hexdigest()==h for name,h in pins.items()),"Replay dependency differs")
    archived={}
    for path in PRIOR:
        prior=json.loads((ROOT/path).read_text())
        archived.update({r["case_id"]:r["payload_sha256"] for r in prior["rows"] if r["arm"]=="weighted"})
    expected=[(name,enabled) for i,name in enumerate(CASES) for enabled in ((False,True) if i%2==0 else (True,False))]
    check([(r["id"],r["blocks_enabled"]) for r in data["rows"]]==expected,"Incomplete or unpaired case roster")
    check(len({r["binary_sha256"] for r in data["rows"]})==1,"Mismatched binaries")
    receipts=0
    seeds={}
    for name in CASES:
        case,oracle=weighted.load_case(name)
        wire=canonical(weighted.solver_input(case))
        digest=sha256(wire).hexdigest()
        ceiling=sum(co+adj for _,_,co,adj in case["costs"])
        for row in (r for r in data["rows"] if r["id"]==name):
            check(row["payload_sha256"]==digest==archived[name] and row["payload_bytes"]==len(wire),"Different payload")
            check(row["quality_budget"]==case["budget"] and row["budget_ns"]==BUDGET_NS,"Different threshold")
            m=row["metrics"]
            check(m["arena_used_bytes"]+m["ffi_buffer_bytes"]<=m["workspace_limit_bytes"]<=67108864,"Workspace cap")
            check(row["blocks_enabled"] or m["block_calls"]==m["block_moves"]==m["block_checks"]==0,"Disabled arm ran a pair")
            incumbent=row["diagnostic_incumbent"]
            mode="on" if row["blocks_enabled"] else "off"
            receipt=private/(name+"-"+mode+".json")
            check(receipt.exists()==bool(m["seed_complete"])==bool(incumbent),"Missing/unexpected incumbent")
            check(row["on_time_verified"]==(row["verified_return_ns"] is not None and row["verified_return_ns"]<=BUDGET_NS),"Deadline mismatch")
            if incumbent:
                check((receipt.stat().st_mode & 0o077)==0,"Receipt file permissions")
                raw=receipt.read_bytes()
                check(sha256(raw).hexdigest()==incumbent["receipt_sha256"],"Receipt digest mismatch")
                record=json.loads(raw)
                check((record["case"],record["mode"],record["payload_sha256"])==(name,mode,digest),"Wrong receipt")
                best=record["channels"]
                raw_units,units=oracle.source_costs(best)
                check((raw_units,units,oracle.raw_scale,oracle.scale)==(incumbent["raw_units"],incumbent["filtered_units"],
                      incumbent["raw_scale"],incumbent["filtered_scale"]),"Original source score or scale")
                check(weighted.check({**case,"budget":ceiling},best)==units==((m["best_cost_hi"]<<64)|m["best_cost_lo"]),"Normalized score mismatch")
                check(units-case["budget"]==incumbent["excess_units"],"Excess mismatch")
                check(seeds.setdefault(name,(m["initial_cost_hi"],m["initial_cost_lo"]))==(m["initial_cost_hi"],m["initial_cost_lo"]),"Different hard seeds' costs")
                if row["status"]=="FEASIBLE":
                    check(oracle.verify(best)==row["published_filtered_units"],"Qualified score mismatch")
                else:
                    check(row["published_filtered_units"] is None and units>case["budget"],"Nonqualified incumbent or publication mismatch")
                receipts+=1
    counts={"enabled":{"qualified":sum(r["on_time_verified"] for r in data["rows"] if r["blocks_enabled"]),"total":6},
            "disabled":{"qualified":sum(r["on_time_verified"] for r in data["rows"] if not r["blocks_enabled"]),"total":6}}
    check(counts==data["qualified"],"Aggregate differs")
    return {"rows":len(expected),"private_receipts_recomputed":receipts,"qualified":counts,"source_members_verified":len(pins)}

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("archive","report","private"):
        parser.add_argument("--"+name,type=Path,required=True)
    options=parser.parse_args()
    print(json.dumps(replay(options.archive,options.report,options.private),sort_keys=True))
