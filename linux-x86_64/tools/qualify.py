#!/usr/bin/env python3
"""Build and run the hardware qualification or replay a retained study."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from jovin.qualification import audit, initialize, lock

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("run","replay"))
    p.add_argument("--out",type=Path)
    args = p.parse_args()
    if args.action=="replay" and not args.out: p.error("replay requires --out")
    out = (args.out or ROOT/"mission_lab"/datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")).resolve()
    print(f"Study directory {out}",flush=True)
    if args.action == "run" and not out.exists():
        build_log = subprocess.check_output(["make","-B","-j4","-f","Makefile.linux","all"],cwd=ROOT,text=True)
        initialize(out,build_log)
    with lock(out):
        gates = audit(out,deep=args.action=="replay")
    if args.action == "replay":
        print(json.dumps({"evidence_verified":True,"gate_results":gates,"study_complete":gates==[True]*4}))
        return 0
    if not all(gates): return 1
    for gate in range(len(gates),4):
        cmd = [sys.executable,"-B",str(ROOT/f"tools/run_gate{gate}.py"),"--out",str(out/f"gate{gate}")]
        rc = subprocess.run(cmd,cwd=ROOT).returncode
        if rc == 75 and gate == 3: rc = subprocess.run(cmd,cwd=ROOT).returncode
        if rc: return rc
    with lock(out): audit(out,deep=True)
    return 0

if __name__=="__main__":
    try: sys.exit(main())
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Qualification stopped: {exc}")
