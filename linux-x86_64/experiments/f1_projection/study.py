"""Matched F1 Linux pilot. Each request receives a paid-in-full caller wall budget."""
import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CASES = ROOT / "fixtures/gate3"
KERNEL = ROOT / "kernels/hx1p_gate3_adreno.cl"
VERIFIER = HERE / ".build/hhx_wcnf_verify"
WORKER = HERE / ".build/worker"
ARMS = ("gpu", "dsatur", "seed_cpu", "seed_gpu")
BUDGET_NS = 2_000_000_000
WORK_RESERVE_NS = 180_000_000
KILL_RESERVE_NS = 65_000_000
RAW_CLOCK = time.CLOCK_MONOTONIC_RAW


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def catalog():
    manifest = json.loads((CASES / "manifest.json").read_text())["cases"]
    cases = sorted((x for x in manifest if x["family"] == "F1_SPECTRUM_KCOL"), key=lambda x: x["id"])
    expected = {f"f1-{tier}-{i:02}" for tier in ("medium", "hard", "frontier") for i in range(1, 9)}
    if len(cases) != 24 or {x["id"] for x in cases} != expected:
        raise ValueError("Incomplete frozen F1 catalog")
    for x in cases:
        if sha(CASES / (x["id"] + ".wcnf")) != x["sha256"]:
            raise ValueError(f"Changed WCNF {x['id']}")
    return [{"id": x["id"], "seed": str(x["seed"]), "sha256": x["sha256"]} for x in cases]


def dsatur(wcnf):
    hard, soft = [], []
    for line in wcnf.splitlines():
        fields = line.split()
        if not fields or fields[0] == "c":
            continue
        if fields[-1] != "0":
            raise ValueError("Incomplete clause")
        clause = tuple(map(int, fields[1:-1]))
        if fields[0] == "h":
            hard.append(clause)
        else:
            soft.append((int(fields[0]), clause))
    groups = [clause for clause in hard if len(clause) == 3 and min(clause) > 0]
    n = len(groups)
    if set(groups) != {(3*v+1, 3*v+2, 3*v+3) for v in range(n)} or n == 0:
        raise ValueError("Unsupported color-variable groups")
    adj = [set() for _ in range(n)]
    for clause in hard:
        if len(clause) == 2 and max(clause) < 0:
            first, second = ((-lit - 1) // 3 for lit in clause)
            if first != second:
                adj[first].add(second)
                adj[second].add(first)
    colors = {}
    neighbors = [set() for _ in range(n)]
    for _ in range(n):
        v = max((i for i in range(n) if i not in colors), key=lambda i: (len(neighbors[i]), len(adj[i]), -i))
        legal = sorted({0, 1, 2} - neighbors[v])
        if not legal:
            return None
        colors[v] = legal[0]
        for other in adj[v]:
            neighbors[other].add(colors[v])
    bits = "".join("1" if colors[v] == c else "0" for v in range(n) for c in range(3))
    def satisfied(row):
        return any((bits[abs(lit)-1] == "1") == (lit > 0) for lit in row)
    if not all(satisfied(clause) for clause in hard):
        raise ValueError("Color decode violates hard rows")
    return {"bits": bits, "cost": str(sum(w for w, row in soft if not satisfied(row)))}


def witness_file(path, candidate):
    path.write_text(f"o {candidate['cost']}\ns SATISFIABLE\nv {candidate['bits']}\n")


def verify(instance, path, candidate, timeout=None):
    witness_file(path, candidate)
    result = subprocess.run([VERIFIER, instance, path], capture_output=True, timeout=timeout, check=True)
    if f"hard_violations=0 soft_cost={candidate['cost']} ".encode() not in result.stdout:
        raise ValueError("Independent verifier did not confirm cost")


def trial(case, arm, scratch):
    start = time.monotonic_ns()
    deadline = start + BUDGET_NS
    instance = CASES / (case["id"] + ".wcnf")
    evidence = {"case": case["id"], "arm": arm, "events": [], "backend": None, "backend_timeout": False}
    best = None
    def receive(candidate, source):
        nonlocal best
        path = scratch / (source + ".witness")
        remaining = (deadline - time.monotonic_ns()) / 1e9
        if remaining <= 0:
            return
        try:
            verify(instance, path, candidate, remaining)
        except subprocess.TimeoutExpired:
            return
        elapsed = time.monotonic_ns() - start
        if elapsed > BUDGET_NS:
            return
        improved = best is None or int(candidate["cost"]) < int(best["cost"])
        evidence["events"].append(dict(candidate, source=source, verified_ns=elapsed, credited=improved))
        if improved:
            best = candidate
    if arm != "gpu":
        seed = dsatur(instance.read_text())
        if seed is not None:
            receive(seed, "dsatur")
    if arm != "dsatur":
        mode = "cpu" if arm == "seed_cpu" else "gpu"
        seed_path = scratch / "dsatur.witness" if best else "-"
        remaining = deadline - time.monotonic_ns()
        native_limit = time.clock_gettime_ns(RAW_CLOCK) + remaining - WORK_RESERVE_NS
        worker_args = [WORKER, mode, instance, seed_path, KERNEL, str(native_limit), case["seed"]]
        try:
            worker = subprocess.run(worker_args, check=True, text=True, capture_output=True,
                                    timeout=max(0, (remaining - KILL_RESERVE_NS) / 1e9))
        except subprocess.TimeoutExpired:
            evidence["backend_timeout"] = True
        else:
            info = json.loads(worker.stdout)
            candidate = info.pop("candidate")
            evidence["backend"] = info
            if candidate is not None:
                receive(candidate, mode)
    evidence["returned_ns"] = time.monotonic_ns() - start
    return evidence


def run_order(cases):
    return [(case, arm) for i, case in enumerate(cases) for arm in ARMS[i%4:]+ARMS[:i%4]]


def fingerprints():
    paths = [HERE / name for name in ("Makefile", "study.py", "worker.c")]
    paths += [ROOT / "src" / f for f in ("hx1p_types.c", "hx1p_wcnf.c", "hx1p_wcnf_io_verify.c",
              "hx1p_oryon_cdcl_wmaxsat.c", "hx1p_gate1_swarm.c", "hx1p_opencl.c", "hx1p_x86_avx2_ir.c")]
    paths += sorted((ROOT/"include").glob("*.h")) + [KERNEL]
    return {str(p.relative_to(ROOT)): sha(p) for p in paths}


def summarize(rows):
    summary = {}
    for arm in ARMS:
        group = [r for r in rows if r["arm"] == arm]
        on_time = [r for r in group if r["returned_ns"] <= BUDGET_NS]
        chosen = [next((e for e in reversed(r["events"]) if e["credited"]), None) for r in on_time]
        costs = {r["case"]: e["cost"] for r, e in zip(on_time, chosen) if e}
        strict = sum(e is not None and e["source"] != "dsatur" and r["events"][0]["source"] == "dsatur" for r, e in zip(on_time, chosen))
        backends = [r["backend"] for r in group if r["backend"] is not None]
        summary[arm] = {"timely_feasible": len(costs), "strict_seed_improvements": strict,
                        "deadline_misses": len(group)-len(on_time), "backend_timeouts": sum(r["backend_timeout"] for r in group),
                        "median_return_ms": round(statistics.median(r["returned_ns"] for r in group)/1e6, 3),
                        "costs": costs}
        if arm in ("gpu", "seed_gpu"):
            summary[arm].update({k: sum(b[k] for b in backends) for k in
                                 ("chains", "dispatches", "host_verified", "seeded_chains", "stagnated_at_48")})
    return summary


def replay(record, scratch):
    if record["sources"] != fingerprints() or record["cases"] != catalog():
        raise ValueError("Changed source or frozen inputs")
    if (record["protocol"] != protocol() or len(record["rows"]) != len(record["cases"]) * len(ARMS)):
        raise ValueError("Changed protocol or schedule")
    for row, (case, arm) in zip(record["rows"], run_order(record["cases"]), strict=True):
        if (row["case"], row["arm"]) != (case["id"], arm):
            raise ValueError("Trial identity differs from schedule")
        instance = CASES / (case["id"] + ".wcnf")
        seed = dsatur(instance.read_text()) if arm != "gpu" else None
        best, seen, last_ns = None, set(), 0
        for e in row["events"]:
            source = e["source"]
            allowed = {"gpu": {"gpu"}, "dsatur": {"dsatur"}, "seed_cpu": {"dsatur","cpu"}, "seed_gpu": {"dsatur","gpu"}}[arm]
            if source not in allowed or source in seen or not last_ns <= e["verified_ns"] <= min(BUDGET_NS,row["returned_ns"]):
                raise ValueError("Invalid trial evidence order or clock")
            if source == "dsatur" and (seen or {"bits": e["bits"], "cost": e["cost"]} != seed):
                raise ValueError("Recorded seed disagrees with deterministic coloring")
            verify(instance, scratch / "replay.witness", e)
            improved = best is None or int(e["cost"]) < best
            if e["credited"] != improved:
                raise ValueError("Incorrect source credit or cost")
            if improved:
                best = int(e["cost"])
            seen.add(source)
            last_ns = e["verified_ns"]
        if row["returned_ns"] < 0 or row["backend_timeout"] and row["backend"] is not None:
            raise ValueError("Inconsistent worker evidence")
        if arm in ("gpu","seed_gpu") and row["backend"] is not None:
            b = row["backend"]
            if (not (0 <= b["seeded_chains"] <= b["chains"] and 0 <= b["host_verified"] <= b["chains"])
                or (arm=="gpu" and (b["seeded_chains"] or b["seed_accepted"]))
                or ("gpu" in seen and b["host_verified"] < 1)):
                raise ValueError("GPU evidence contradicts provenance")
    if record["summary"] != summarize(record["rows"]):
        raise ValueError("Changed summary")


def protocol():
    return {"budget_ns": BUDGET_NS, "worker_reserve_ns": WORK_RESERVE_NS, "kill_reserve_ns": KILL_RESERVE_NS,
            "batch_width": 8, "steps": 192, "shard_steps": 16, "cpu_max_learned": 65536,
            "arms": list(ARMS), "repeats": 1}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "replay"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    subprocess.run(["make","-s","-C",HERE], check=True)
    with tempfile.TemporaryDirectory(prefix="f1-projection-") as tmp:
        scratch = Path(tmp)
        if args.action == "replay":
            sidecar = args.path.with_suffix(".sha256")
            if sha(args.path) != sidecar.read_text().split()[0]:
                raise ValueError("Run file checksum mismatch")
            record = json.loads(args.path.read_text())
            replay(record, scratch)
            print(f"Verified {len(record['rows'])} matched trials")
            return
        if args.path.exists() or args.path.with_suffix(".sha256").exists():
            raise FileExistsError(args.path)
        cases = catalog()
        record = {"schema": 1, "protocol": protocol(), "sources": fingerprints(), "cases": cases,
                  "binaries": {"worker": sha(WORKER), "verifier": sha(VERIFIER)},
                  "host": {"platform": platform.platform(), "python": platform.python_version(),
                           "compiler": subprocess.check_output(["gcc","-dumpfullversion"],text=True).strip(),
                           "available_cpus": sorted(os.sched_getaffinity(0)),
                           "gpu": subprocess.check_output(["nvidia-smi","--query-gpu=name,driver_version","--format=csv,noheader"],text=True).strip()},
                  "rows": []}
        for i, (case, arm) in enumerate(run_order(cases), 1):
            row = trial(case, arm, scratch)
            record["rows"].append(row)
            if i % 4 == 0: print(f"{i}/96 trials", flush=True)
        record["summary"] = summarize(record["rows"])
        replay(record, scratch)
        args.path.parent.mkdir(exist_ok=True, parents=True)
        with args.path.open("x") as f:
            json.dump(record, f, indent=2)
            f.write("\n")
        digest = sha(args.path)
        args.path.with_suffix(".sha256").write_text(f"{digest}  {args.path.name}\n")
        print(digest)


if __name__ == "__main__":
    main()
