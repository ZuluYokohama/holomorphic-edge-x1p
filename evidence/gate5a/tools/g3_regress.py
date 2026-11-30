"""Gate 3 regression, r1 vs r2, paired. Run only on a quiet machine (after Gate 5a).

Pre-registered (2026-11-29, before any r2 Gate 3 run):
  * Jobs: the scored Gate 3 run's own jobs (same fixture, arm, budget, seed, argv), arms A and C.
      - 10 s: all 96 cases.   - 30 s: the 12 "-01" cases (one per family x tier).
  * Each job runs twice back to back: r1 (the scored binaries in the run's bin/) and r2 (snapshot in hx5/r2bin).
    Order alternates by job index so neither version always runs first.
  * Cost of a trial = min credited (verifier-replayed) witness cost; no credited witness = no score.
  * Score = (ref + 1) / (cost + 1), 0 without a witness; ref = min cost for that job over
    {r1 scored, r1 rerun, r2}. Same normalization for all three sets.
  * Pass, per arm x budget: r2 mean score >= lower bound of the 95% bootstrap CI of the r1-rerun mean
    (10000 resamples, seed 20261129), and r2 finds a witness on every job where the r1 rerun did.
    The paired difference r2 - r1 (mean and 95% CI) and r1-rerun vs r1-scored are reported alongside.

Usage:  python g3_regress.py run      (resumable; appends g3r/results.jsonl)
        python g3_regress.py score    (writes g3r/summary.json)
        env G3R_LIMIT=n runs only the first n jobs (smoke test).
"""
import hashlib, json, ntpath, os, random, shutil, subprocess, sys, time
from pathlib import Path

REPO = Path(r"C:\Users\Deving-1\Documents\ChatGPT\NW_ENGINE_PRO 2\holomorphic_edge_x1p")
RUN = REPO / r"mission_lab\runs\20261129T090436Z-3d7f4c27"
HX5 = Path(r"C:\Users\Deving-1\hx5")
OUT = HX5 / "g3r"
R2BIN = HX5 / "r2bin"
ARMS = ("A", "C")
SEED = 20261129


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def scored_jobs():
    start, jobs = {}, []
    for line in open(RUN / "gate3/trials.jsonl", encoding="utf-8"):
        e = json.loads(line)["body"]["event"]
        if e["kind"] == "started":
            start[e["slot"]] = e
        elif e["kind"] == "committed":
            j = start[e["slot"]]["job"]
            if j["arm"] not in ARMS:
                continue
            if j["budget_ms"] == 30000 and not j["case"].endswith("-01"):
                continue
            cap = RUN / "gate3" / e["capture"]["path"]
            jobs.append({**j, "capture": str(cap)})
    jobs.sort(key=lambda j: (j["budget_ms"], j["arm"], j["case"]))
    return jobs


def parse(stdout_text):
    try:
        doc = json.loads(stdout_text.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"parsed": False}
    clock = doc.get("clock", {})
    credited = [w for w in doc.get("witnesses", []) if w.get("credited") and w.get("replay_exit") == 0]
    cost = min((int(w["cost"]) for w in credited), default=None)
    ttff = None
    if credited and clock.get("frequency"):
        ttff = (min(w["qpc"] for w in credited) - clock["origin"]) / clock["frequency"]
    return {"parsed": True, "passed": doc.get("passed"), "cost": cost, "ttff_s": ttff,
            "witnesses": len(credited), "budget": doc.get("budget"), "memory": doc.get("memory")}


def snapshot_r2():
    R2BIN.mkdir(exist_ok=True)
    for name in ("hx1p_gate3.exe", "hx1p_gate3_adreno.exe", "hhx_wcnf_verify.exe"):
        dst = R2BIN / name
        if not dst.exists():
            shutil.copy2(REPO / "build" / name, dst)
    return {n: sha(R2BIN / n) for n in ("hx1p_gate3.exe", "hx1p_gate3_adreno.exe", "hhx_wcnf_verify.exe")}


def run():
    OUT.mkdir(exist_ok=True)
    hashes = snapshot_r2()
    (OUT / "r2bin.json").write_text(json.dumps(hashes, indent=1))
    done = set()
    results = OUT / "results.jsonl"
    if results.exists():
        for line in open(results, encoding="utf-8"):
            r = json.loads(line)
            done.add((r["version"], r["case"], r["arm"], r["budget_ms"]))
    jobs = scored_jobs()
    limit = int(os.environ.get("G3R_LIMIT", "0")) or len(jobs)
    for index, job in enumerate(jobs[:limit]):
        argv0 = json.load(open(job["capture"], encoding="utf-8"))["argv"]
        order = ("r1", "r2") if index % 2 == 0 else ("r2", "r1")
        for version in order:
            key = (version, job["case"], job["arm"], job["budget_ms"])
            if key in done:
                continue
            folder = OUT / version / f"{job['case']}-{job['arm']}-{job['budget_ms']}"
            if folder.exists():
                shutil.rmtree(folder)
            folder.mkdir(parents=True)
            argv = list(argv0)
            if version == "r2":
                argv[0] = str(R2BIN / ntpath.basename(argv0[0]))
                argv[7] = str(R2BIN / "hhx_wcnf_verify.exe")
            argv[8] = str(folder / "incidents")
            t0 = time.monotonic()
            try:
                proc = subprocess.run(argv, cwd=folder, capture_output=True, timeout=job["budget_ms"] / 1000 + 45)
                rc, out, err = proc.returncode, proc.stdout, proc.stderr
            except subprocess.TimeoutExpired as e:
                rc, out, err = "timeout", e.stdout or b"", e.stderr or b""
            wall = time.monotonic() - t0
            (folder / "stdout.log").write_bytes(out)
            (folder / "stderr.log").write_bytes(err)
            row = {"version": version, "case": job["case"], "family": job["family"], "tier": job["tier"],
                   "arm": job["arm"], "budget_ms": job["budget_ms"], "seed": job["seed"], "rc": rc,
                   "wall_s": round(wall, 3), "binary_sha256": sha(argv[0]),
                   **parse(out.decode("utf-8", "replace"))}
            with open(results, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            print(f"{index:3d} {version} {job['arm']} {job['budget_ms']//1000:2d}s {job['case']:16s} "
                  f"cost={row.get('cost')} rc={rc} wall={wall:.1f}", flush=True)
            time.sleep(1.25)   # same settle as the scored harness


def mean_ci(values, rng):
    n = len(values)
    if n == 0:
        return None
    means = sorted(sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(10000))
    return {"mean": sum(values) / n, "lo": means[249], "hi": means[9749], "n": n}


def score():
    rows = [json.loads(l) for l in open(OUT / "results.jsonl", encoding="utf-8")]
    scored = {}
    for job in scored_jobs():
        text = (Path(job["capture"]).parent / "stdout.log").read_text(encoding="utf-8", errors="replace")
        scored[(job["case"], job["arm"], job["budget_ms"])] = parse(text).get("cost")
    by = {(r["version"], r["case"], r["arm"], r["budget_ms"]): r.get("cost") for r in rows}
    rng = random.Random(SEED)
    summary = {}
    for arm in ARMS:
        for budget in (10000, 30000):
            keys = sorted(k for k in scored if k[1] == arm and k[2] == budget
                          and ("r1", *k) in by and ("r2", *k) in by)
            if not keys:
                continue
            s = {"r1_scored": [], "r1": [], "r2": []}
            lost = []
            for k in keys:
                costs = {"r1_scored": scored[k], "r1": by[("r1", *k)], "r2": by[("r2", *k)]}
                found = [c for c in costs.values() if c is not None]
                ref = min(found) if found else None
                for name, c in costs.items():
                    s[name].append(0.0 if c is None or ref is None else (ref + 1) / (c + 1))
                if costs["r1"] is not None and costs["r2"] is None:
                    lost.append(k[0])
            diff = [b - a for a, b in zip(s["r1"], s["r2"])]
            cis = {name: mean_ci(v, rng) for name, v in s.items()}
            cis["r2_minus_r1"] = mean_ci(diff, rng)
            cis["r1_minus_r1_scored"] = mean_ci([b - a for a, b in zip(s["r1_scored"], s["r1"])], rng)
            cis["r2_lost_witness_cases"] = lost
            cis["pass"] = cis["r2"]["mean"] >= cis["r1"]["lo"] and not lost
            summary[f"{arm}_{budget // 1000}s"] = cis
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1))
    for name, c in summary.items():
        print(f"{name:7s} n={c['r2']['n']:3d} r1={c['r1']['mean']:.4f} [{c['r1']['lo']:.4f},{c['r1']['hi']:.4f}] "
              f"r2={c['r2']['mean']:.4f} diff={c['r2_minus_r1']['mean']:+.4f} "
              f"[{c['r2_minus_r1']['lo']:+.4f},{c['r2_minus_r1']['hi']:+.4f}] lost={len(c['r2_lost_witness_cases'])} "
              f"pass={c['pass']}")


if __name__ == "__main__":
    {"run": run, "score": score}[sys.argv[1]]()
