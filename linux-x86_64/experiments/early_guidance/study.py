"""Build, run, resume, and authenticate the early-guidance experiment."""
import argparse
import ast
import contextlib
import fcntl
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
sys.path.insert(0, str(ROOT))
from evaluate import check_cohort, check_trial, schedule
from jovin.evidence import LedgerChain, anchored_append, canonical_json, sha256_file
from jovin.oversight import mission, save, tracked
from jovin.qualification import context, events, hashes, journal, lock, read, require

PROTOCOL = HERE / "protocol.json"
QUALIFIED = ROOT / "mission_lab/gtx1060-production"
BOUNDARY = HERE.parent / "boundary_map"
MANIFEST = ROOT / "fixtures/gate3/manifest.json"
CASES = read(MANIFEST)["cases"]
BY_ID = {c["id"]: c for c in CASES}
COHORTS = ("instrumentation", "confirmation")


def tree_digest(path):
    require(path.is_dir() and not path.is_symlink(), f"Missing evidence directory {path}")
    return hashlib.sha256(canonical_json(hashes(path))).hexdigest()


def frozen_parents():
    records = {}
    for name, root in (("qualified", QUALIFIED), ("operator", BOUNDARY/"results")):
        with lock(root):
            rows = events(root)
            tag, state = context(root)
            require(rows[0]["artifacts"] == hashes(root/"setup"), f"{name} setup changed")
            identity = {"run_id": tag, "ledger_head": read(state/"head.json")}
            if name == "qualified":
                require(len(rows) == 5 and all(e["passed"] for e in rows[1:]) and
                        [e["gate"] for e in rows[1:]] == [0, 1, 2, 3], "Qualification incomplete")
                require(tracked() == read(root/"setup/inputs.json"), "Qualified source or executable changed")
                verdict = sha256_file(root/"gate3/verdict.json")
                require(rows[-1]["artifacts"]["verdict.json"] == verdict, "Qualified verdict changed")
            else:
                require([r["stage"] for r in rows] == ["inventory", "numeric", "paired", "verdict"] and
                        rows[-1]["artifacts"] == hashes(root/"verdict"), "Boundary-map verdict changed")
                expected = read(root/"setup/inputs.json")
                require(all(sha256_file(BOUNDARY/p) == h for p, h in expected.items()), "Boundary-map build changed")
                verdict = sha256_file(root/"verdict/results.json")
            records[name] = {**identity, "verdict_sha256": verdict}
    return records


def source_files():
    files = [p for sub in (HERE, HERE/"checks") for p in sub.iterdir()
             if p.is_file() and (p.suffix in {".py", ".c", ".h", ".inc", ".wcnf"}
                                 or p.name in {"Makefile", "protocol.json"})]
    files += [p for p in (HERE/"build").iterdir() if p.is_file() and
              (p.suffix in {".c", ".h", ".o"} or p.name == "arm_d")]
    return sorted(files)


def source_manifest():
    return {str(p.relative_to(HERE)): sha256_file(p) for p in source_files()}


def ast_manifest():
    clang = shutil.which("clang-18") or str(ROOT/".deps/ubuntu/usr/bin/clang-18")
    flags = ["-x", "c", "-std=c11", "-DHX1P_GATE3=1", "-ffp-contract=off",
             "-I.", "-Ibuild", "-I../boundary_map", "-I../../include", "-I../../.deps/ubuntu/usr/include"]
    output = {}
    for p in source_files():
        relative = str(p.relative_to(HERE))
        if p.suffix == ".py":
            dump = ast.dump(ast.parse(p.read_text())).encode()
        elif p.suffix in {".c", ".h"}:
            dump = subprocess.check_output([clang, *flags, "-Xclang", "-ast-dump", "-fsyntax-only", relative], cwd=HERE)
            dump = re.sub(rb"\b0x[0-9a-fA-F]+\b", b"PTR", dump)
        else:
            continue
        output[relative] = hashlib.sha256(dump).hexdigest()
    return {"compiler": subprocess.check_output([clang, "--version"], text=True).splitlines()[0],
            "flags": flags, "files": output, "inherited_jovin_controls": read(QUALIFIED/"setup/ast.json")["jovin_controls"]}


def plan():
    protocol = read(PROTOCOL)
    schedules = {name: schedule(CASES, name) for name in COHORTS}
    for name, jobs in schedules.items():
        cfg = protocol["cohorts"][name]
        require(len(jobs) == len({j["slot"] for j in jobs}) == cfg["trials"] and
                len({j["case_id"] for j in jobs}) == cfg["cases"], f"Schedule mismatch {name}")
        require({j["mode"] for j in jobs} == set(protocol["modes"]) and
                all(j["budget_ms"] == protocol["budget_ms"] for j in jobs), "Protocol mismatch")
    return schedules


def expected_actions(schedules):
    actions = [("setup", "setup", None), ("controls", "controls", None)]
    for cohort, jobs in schedules.items():
        for job in jobs:
            actions.append(("trial", f"{cohort}/{job['slot']}", job))
        actions.append((cohort, f"summaries/{cohort}", None))
    actions.append(("verdict", "verdict", None))
    return actions


def receipt(action, directory):
    kind, relative, _ = action
    return {"stage": kind, "path": relative, "tree_sha256": tree_digest(directory)}


def initialize(out, schedules):
    parents = frozen_parents()
    out.parent.mkdir(parents=True, exist_ok=True)
    tag = "hhx-" + uuid.uuid4().hex
    state = ROOT/".state"/tag
    state.mkdir(mode=0o700)
    key = state/"key"
    with os.fdopen(os.open(key, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600), "wb") as stream:
        stream.write(secrets.token_bytes(32))
    save(state/"location.json", str(out))
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".early-setup-") as tmp:
        stage = Path(tmp)/"study"
        setup = stage/"setup"
        setup.mkdir(parents=True)
        build = subprocess.check_output(["make", "-B", "all"], cwd=HERE, text=True)
        save(setup/"build.json", {"commands": build.splitlines(),
                                 "gcc": subprocess.check_output(["gcc", "--version"], text=True).splitlines()[0]})
        save(setup/"ast.json", ast_manifest())
        save(setup/"sources.json", source_manifest())
        save(setup/"protocol.json", read(PROTOCOL))
        save(setup/"schedule.json", schedules)
        save(setup/"inputs.json", {"sources": sha256_file(setup/"sources.json"),
                                   "protocol": sha256_file(setup/"protocol.json"),
                                   "schedule": sha256_file(setup/"schedule.json"),
                                   "corpus_manifest": sha256_file(MANIFEST), "parents": parents})
        gpu = subprocess.check_output(["nvidia-smi", "--query-gpu=name,pci.bus_id,driver_version,memory.total",
                                       "--format=csv"], text=True).strip()
        cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                   if line.startswith("model name"))
        save(setup/"hardware.json", {"cpu": cpu, "gpu": gpu, "kernel": platform.release(),
                                     "affinity": sorted(os.sched_getaffinity(0))})
        save(setup/"identity.json", {"run_id": tag, "experiment": "early-guidance-v1", "parents": parents})
        mission(setup, key, tag)
        ledger = LedgerChain(stage/"jovin.jsonl", key.read_bytes())
        anchored_append(ledger, tag, receipt(("setup", "setup", None), setup), state/"head.json")
        os.rename(stage, out)


def show_controls():
    completed = subprocess.run([sys.executable, "-B", "checks/run.py"], cwd=HERE,
                               text=True, capture_output=True)
    require(completed.returncode == 0, f"Native controls failed: {completed.stderr} {completed.stdout}")
    checks = json.loads(completed.stdout)
    require(checks["passed"] and checks["first_changed_variable"] > 16 and checks["shadow_ranking_matched"]
            and checks["fixed_exclusion"], "Startup controls did not pass")
    return checks


def cohort_result(out, name):
    result = check_cohort(out/name, CASES, name)
    if name == "instrumentation":
        for mode in ("rational", "diagonal"):
            require(result["variants"][mode]["trials_with_changed_branch"] > 0,
                    f"No startup-attributed branch observed in {mode} instrumentation")
    return result


def run_trial(target, job):
    case = BY_ID[job["case_id"]]
    command = [HERE/"build/arm_d", ROOT/case["path"], "D", str(job["budget_ms"]), job["seed"],
               ROOT/"kernels/hx1p_gate3_adreno.cl", "f16c_fp32", ROOT/"build/hhx_wcnf_verify",
               target/"witnesses", job["mode"]]
    begin = time.monotonic_ns()
    run = subprocess.run(command, cwd=ROOT, timeout=30, text=True, capture_output=True)
    elapsed = time.monotonic_ns() - begin
    require(run.returncode == 0, f"{job['slot']} returned {run.returncode}: {run.stdout} {run.stderr}")
    save(target/"run.json", {"job": job, "exit_code": run.returncode, "wall_ns": elapsed,
                             "native": json.loads(run.stdout), "stderr": run.stderr})
    check_trial(target, job, case)


def make_artifact(out, action, target):
    kind, _, job = action
    if kind == "controls":
        save(target/"controls.json", show_controls())
    elif kind == "trial":
        run_trial(target, job)
    elif kind in COHORTS:
        save(target/"results.json", cohort_result(out, kind))
    elif kind == "verdict":
        save(target/"results.json", {c: read(out/"summaries"/c/"results.json") for c in COHORTS})
    else:
        raise ValueError(f"Unknown stage {kind}")


def recover_capture(out, ledger, tag, state, actions):
    pending = state/"capture.json"
    if not pending.exists():
        return
    capture = read(pending)
    idx = capture["sequence"]
    require(idx in {ledger.sequence, ledger.sequence-1} and idx < len(actions), "Invalid pending position")
    action = actions[idx]
    destination = out/action[1]
    work = out/".in-progress"
    if not destination.exists():
        require(idx == ledger.sequence and work.exists(), "Pending artifacts lost")
        require(receipt(action, work) == capture["receipt"], "Staged evidence changed")
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.rename(work, destination)
    require(receipt(action, destination) == capture["receipt"], "Pending receipt changed")
    if idx == ledger.sequence:
        anchored_append(ledger, tag, capture["receipt"], state/"head.json")
    pending.unlink()


def audit(out, schedules, actions, rows):
    require(0 < len(rows) <= len(actions), "Unexpected evidence length")
    for action, event in zip(actions, rows):
        require(receipt(action, out/action[1]) == event, f"Invalid receipt for {action[1]}")
    require(read(out/"setup/identity.json")["experiment"] == "early-guidance-v1", "Wrong study")
    require(read(out/"setup/schedule.json") == schedules and read(out/"setup/protocol.json") == read(PROTOCOL),
            "Frozen protocol or schedule changed")
    require(read(out/"setup/sources.json") == source_manifest(), "Experimental source or binary changed")
    frozen = read(out/"setup/inputs.json")
    require(frozen["parents"] == frozen_parents() and frozen["corpus_manifest"] == sha256_file(MANIFEST),
            "Frozen predecessors changed")


def run(out, schedules, actions):
    ledger, tag, state = journal(out)
    recover_capture(out, ledger, tag, state, actions)
    rows = events(out)
    audit(out, schedules, actions, rows)
    work = out/".in-progress"
    if work.exists():
        # A process stopped before it produced a complete and independently checked capture.
        stash = out/".interrupted"
        stash.mkdir(exist_ok=True)
        os.rename(work, stash/uuid.uuid4().hex)
    for idx in range(len(rows), len(actions)):
        action = actions[idx]
        require(not (out/action[1]).exists(), f"Unexpected unjournaled output {action[1]}")
        work.mkdir()
        make_artifact(out, action, work)
        save(state/"capture.json", {"sequence":idx, "receipt":receipt(action, work)})
        recover_capture(out, ledger, tag, state, actions)
        if action[0] != "trial" or ledger.sequence % 32 == 0:
            print(json.dumps({"committed":ledger.sequence,"of":len(actions),"last":action[1]}), flush=True)


def replay(out, schedules, actions):
    rows = events(out)
    require(len(rows) == len(actions), "Study incomplete")
    audit(out, schedules, actions, rows)
    tag, state = context(out)
    mission(out/"setup", state/"key", tag, replay=True)
    require(read(out/"controls/controls.json") == show_controls(), "Controls did not reproduce")
    result = {}
    for cohort in COHORTS:
        result[cohort] = cohort_result(out, cohort)
        require(result[cohort] == read(out/"summaries"/cohort/"results.json"), f"{cohort} replay mismatch")
    require(result == read(out/"verdict/results.json"), "Verdict replay mismatch")
    print(json.dumps({"run_id":tag, "authenticated_receipts":len(rows),
                      "trials":sum(map(len, schedules.values())), "replay":"passed"}), flush=True)


@contextlib.contextmanager
def build_lock():
    # The executable and the physical GPU are shared across replications.
    fd = os.open(HERE, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["run", "replay"])
    parser.add_argument("--out", type=Path, default=HERE/"results")
    args = parser.parse_args()
    output = args.out.resolve()
    schedules = plan()
    actions = expected_actions(schedules)
    with build_lock():
        if args.action == "run" and not output.exists():
            initialize(output, schedules)
        with lock(output):
            if args.action == "run":
                run(output, schedules, actions)
            replay(output, schedules, actions)
