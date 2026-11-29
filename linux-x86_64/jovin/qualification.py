"""Authenticated stage transitions and independent evidence replay."""
import argparse
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import uuid
from pathlib import Path

from .evidence import LedgerChain, anchored_append, recover_append, canonical_json, sha256_file
from .oversight import ROOT, inventory, mission, save, tracked

GRAPH = ROOT / "control_graph.json"
STATE = ROOT / ".state"
REPORTS = ("gate0.json", "gate1.json", "gate2.json", "verdict.json")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_bytes())


def hashes(directory):
    result = {}
    for p in sorted(directory.rglob("*")):
        require(not p.is_symlink(), f"Symlink in evidence: {p}")
        if p.is_file():
            result[str(p.relative_to(directory))] = sha256_file(p)
    return result


def context(root):
    identity = read(root / "setup/identity.json")
    tag = identity["run_id"]
    require(re.fullmatch(r"hhx-[0-9a-f]{32}", tag), "Invalid run identity")
    state = STATE / tag
    require(read(state / "location.json") == str(root.resolve()), "Run path identity mismatch")
    return tag, state


def journal(root):
    tag, state = context(root)
    recover_append(root/"jovin.jsonl",state/"head.json")
    return LedgerChain(root/"jovin.jsonl", (state/"key").read_bytes()), tag, state


def append(root, event):
    ledger, tag, state = journal(root)
    anchored_append(ledger,tag,event,state/"head.json")


@contextlib.contextmanager
def lock(root):
    _, state = context(root)
    with (state/"lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def initialize(root, build_log=None):
    root.mkdir(parents=True, exist_ok=False)
    setup = root/"setup"
    setup.mkdir()
    tag = "hhx-"+uuid.uuid4().hex
    state = STATE/tag
    state.mkdir(mode=0o700, parents=True)
    key = state/"key"
    with os.fdopen(os.open(key,os.O_EXCL|os.O_CREAT|os.O_WRONLY,0o600),"wb") as f:
        f.write(secrets.token_bytes(32))
    save(state/"location.json",str(root.resolve()))
    save(setup/"identity.json",{"run_id":tag,"archive_sha256":"be0039ffb83c783188b11c593860596a94b8dc534c90a11efe96dc79481c335c"})
    inventory(setup,build_log)
    mission(setup,key,tag)
    append(root,{"stage":"setup","artifacts":hashes(setup)})


def events(root):
    ledger, tag, state = journal(root)
    ok, count, head = ledger.verify_all()
    require(ok and read(state/"head.json")=={"sequence":count,"head":head}, "Gate ledger head mismatch")
    rows = [json.loads(line)["body"] for line in ledger.path.read_text().splitlines()]
    require(all(x["study"]==tag for x in rows), "Mixed study ledger")
    return [x["event"] for x in rows]


def verify_curve(result, incidents, fixture):
    curve = result["curve"]
    expected = set()
    old_cost = None
    old_ticks = 0
    for i, point in enumerate(curve):
        ticks = point["ticks"]
        cost = int(point["cost"])
        require(point["verified"] is True and point["serial"] == i and
                old_ticks <= ticks <= result["frequency"] * result["budget_ms"] // 1000 and
                (old_cost is None or cost < old_cost), "Invalid credited witness curve")
        old_cost, old_ticks = cost, ticks
        witness = incidents / f"witness-{i:04d}.log"
        expected.add(witness.name)
        verify_witness(fixture,witness,cost)
        require((incidents/f"verify-{i:04d}.log").is_file(),"Missing verifier output")
    require(expected == {p.name for p in incidents.glob("witness-*.log")}, "Credited witness set mismatch")


def verify_witness(fixture, witness, cost):
    require(witness.is_file(), f"Missing claimed witness {witness}")
    p = subprocess.run([ROOT/"build/hhx_wcnf_verify",fixture,witness],capture_output=True,text=True)
    require(p.returncode == 0 and f"soft_cost={cost}" in p.stdout.split(),
            f"Independent witness verification failed for {witness}")


def predicate(gate, directory, deep=False):
    report = read(directory/REPORTS[gate])
    if gate == 0:
        raw = report["raw"]
        if deep: verify_witness(ROOT/"fixtures/gate0-wide.wcnf",directory/"wide.witness",18446744073709551622)
        return (all(report["checks"].values()) and raw["wcnf"]["rejections"] == 29 and
                raw["cpu"]["optima"] == 5 and raw["hardware"]["device_readback"] is True)
    if gate == 1:
        runs = report["runs"]
        keys = {(r["case"],r["arm"],r["budget_ms"]) for r in runs}
        grid = {(f"case-{i:02d}",a,b) for i in range(1,21) for a in "ABCD" for b in (1000,5000,15000)}
        for r in runs:
            if deep:
                verify_curve(r,directory/"incidents"/f"{r['case']}-{r['budget_ms']}ms-{r['arm']}",ROOT/"fixtures/gate1"/(r["case"]+".wcnf"))
        return len(runs)==240 and keys==grid and all(r["passed"] and r["exit_code"]==0 for r in runs)
    if gate == 2:
        pairs = report["pairs"]
        for pair in pairs:
            for mode in ("fused","sliced"):
                r = pair[mode]
                if deep and r.get("found"):
                    verify_witness(ROOT/"fixtures/gate2"/pair["fixture"],directory/(pair["pair"]+"."+mode+".witness"),r["cost"])
        return (len(pairs)==10 and report["passed_trials"]==20 and
                all(p["bit_exact"] and all(p[m]["separate_verify_ok"] for m in ("fused","sliced")) for p in pairs))
    from tools.run_gate3 import summarize_study
    return report == summarize_study(directory, deep=deep) and report["passed"]


def audit(root, deep=False):
    rows = events(root)
    require(rows and rows[0] == {"stage":"setup","artifacts":hashes(root/"setup")}, "Setup evidence mismatch")
    require(read(root/"setup/inputs.json")==tracked(), "Source, binary, fixture or policy changed")
    if deep:
        tag,state = context(root)
        mission(root/"setup",state/"key",tag,replay=True)
    gates = []
    for event in rows[1:]:
        g = len(gates)
        require(g < 4 and event["gate"] == g, "Gate order mismatch")
        require(all(gates[p] for p in read(GRAPH)["gates"][g]["depends_on"]), "Failed predecessor")
        d = root/f"gate{g}"
        require(event["artifacts"] == hashes(d), f"Gate {g} artifact mismatch")
        passed = predicate(g,d,deep)
        require(event["passed"] == passed, f"Gate {g} predicate mismatch")
        gates.append(passed)
    return gates


def guarded(gate, run):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--out", type=Path, default=ROOT/f"mission_lab/latest/gate{gate}")
    known,_ = parser.parse_known_args()
    directory = known.out.resolve()
    root = directory.parent
    try:
        require(directory.name == f"gate{gate}", f"Use the study's gate{gate} output directory")
        with lock(root):
            gates = audit(root)
            require(len(gates)==gate and all(gates), f"Gate {gate} needs sealed passing predecessors")
            if gate:
                expected = read(root/"gate0/gate0.json")["raw"]["hardware"]
                live = subprocess.run([ROOT/"build/hx1p_probe_linux"],capture_output=True,text=True)
                require(live.returncode==0 and json.loads(live.stdout)==expected,"Qualified hardware or driver changed")
            if gate < 3: require(not directory.exists(),"Gate output already exists")
            code = run()
            if not (directory / REPORTS[gate]).is_file(): return code or 75
            passed = predicate(gate,directory,deep=True)
            append(root,{"gate":gate,"passed":passed,"artifacts":hashes(directory)})
            return 0 if passed and code == 0 else 1
    except (ValueError, OSError, KeyError) as exc:
        print(f"Gate {gate} stopped: {exc}",file=sys.stderr)
        return 2
