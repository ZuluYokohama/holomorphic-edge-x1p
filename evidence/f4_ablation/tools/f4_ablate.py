"""F4 ablation: which r2 change costs Arm A on the F4 coupled-separator family? Run on a quiet machine.

Pre-registered (2026-11-30, before any ablation run):
  * Jobs: every scored Gate 3 job with family F4 and arm A (24 cases x {10 s, 30 s} = 48), same fixture,
    budget, seed and argv as the scored run.
  * Versions, each run once per job, order rotated by job index:
      r1         the scored r1 binary (run's bin/)
      r2.1       r2bin/hx1p_gate3.exe (byte-identical to ablate/base)
      norestart  r2.1 with Luby restarts disabled (HX1P_ABLATE_NO_RESTART=1)
      noreduce   r2.1 with learned-clause reduction disabled; a full table stops that search as in r1
                 (HX1P_ABLATE_NO_REDUCE=1)
      neither    both disabled
  * Cost = min credited (verifier-replayed) witness cost. Score = (ref + 1) / (cost + 1), 0 without a witness,
    ref = min over all five versions and the scored r1 cost for that job.
  * Report per budget: mean score per version with 95% bootstrap CI, and paired differences
    (variant - r2.1) and (variant - r1), 10000 resamples, seed 20261129.
  * Attribution rule: a change is implicated if disabling it raises the score over r2.1 with the paired 95% CI
    of (variant - r2.1) above 0 at either budget. If "neither" is still below r1 (paired CI below 0), the
    remaining gap is attributed to the changes not ablated here (in-place watches, incremental bound,
    VSIDS re-sift, memory planner), jointly.
  * One run per version per job; multi-threaded search is not deterministic, so single-job differences
    (e.g. f4-frontier-01) are reported as anecdotes, not findings.

Usage: python f4_ablate.py run | score
"""
import json, ntpath, os, random, shutil, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import g3_regress as g  # noqa: E402

HX5 = Path(r"C:\Users\Deving-1\hx5")
OUT = HX5 / "f4ab"
VERSIONS = {"r1": None, "r2.1": HX5 / "r2bin/hx1p_gate3.exe", "norestart": HX5 / "ablate/norestart/hx1p_gate3.exe",
            "noreduce": HX5 / "ablate/noreduce/hx1p_gate3.exe", "neither": HX5 / "ablate/neither/hx1p_gate3.exe"}
NAMES = list(VERSIONS)


def jobs():
    start, out = {}, []
    for line in open(g.RUN / "gate3/trials.jsonl", encoding="utf-8"):
        e = json.loads(line)["body"]["event"]
        if e["kind"] == "started":
            start[e["slot"]] = e
        elif e["kind"] == "committed":
            j = start[e["slot"]]["job"]
            if j["arm"] == "A" and j["case"].startswith("f4-"):
                out.append({**j, "capture": str(g.RUN / "gate3" / e["capture"]["path"])})
    out.sort(key=lambda j: (j["budget_ms"], j["case"]))
    return out


def run():
    OUT.mkdir(exist_ok=True)
    results = OUT / "results.jsonl"
    done = set()
    if results.exists():
        for line in open(results, encoding="utf-8"):
            r = json.loads(line)
            done.add((r["version"], r["case"], r["budget_ms"]))
    js = jobs()
    assert len(js) == 48, len(js)
    for index, job in enumerate(js):
        argv0 = json.load(open(job["capture"], encoding="utf-8"))["argv"]
        order = NAMES[index % 5:] + NAMES[:index % 5]
        for version in order:
            if (version, job["case"], job["budget_ms"]) in done:
                continue
            folder = OUT / version / f"{job['case']}-{job['budget_ms']}"
            if folder.exists():
                shutil.rmtree(folder)
            folder.mkdir(parents=True)
            argv = list(argv0)
            if VERSIONS[version] is not None:
                argv[0] = str(VERSIONS[version])
            argv[8] = str(folder / "incidents")
            t0 = time.monotonic()
            try:
                p = subprocess.run(argv, cwd=folder, capture_output=True, timeout=job["budget_ms"] / 1000 + 45)
                rc, out, err = p.returncode, p.stdout, p.stderr
            except subprocess.TimeoutExpired as e:
                rc, out, err = "timeout", e.stdout or b"", e.stderr or b""
            wall = time.monotonic() - t0
            (folder / "stdout.log").write_bytes(out)
            (folder / "stderr.log").write_bytes(err)
            text = out.decode("utf-8", "replace")
            row = {"version": version, "case": job["case"], "budget_ms": job["budget_ms"], "seed": job["seed"],
                   "order": order.index(version), "rc": rc, "wall_s": round(wall, 3),
                   "binary_sha256": g.sha(argv[0]), **g.parse(text)}
            try:
                cpu = json.loads(text.strip().splitlines()[-1]).get("cpu", {})
                row["cpu_stats"] = {k: cpu.get(k) for k in ("searches", "restarts", "decisions", "conflicts", "learned",
                                                            "resource_stops")}
            except (ValueError, IndexError, AttributeError):
                pass
            with open(results, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            print(f"{index:2d} {job['budget_ms']//1000:2d}s {job['case']:16s} {version:9s} cost={row.get('cost')} rc={rc} "
                  f"wall={wall:.1f}", flush=True)
            time.sleep(1.25)


def score():
    rows = [json.loads(l) for l in open(OUT / "results.jsonl", encoding="utf-8")]
    by = {(r["version"], r["case"], r["budget_ms"]): r.get("cost") for r in rows}
    scored = {}
    for j in jobs():
        text = (Path(j["capture"]).parent / "stdout.log").read_text(encoding="utf-8", errors="replace")
        scored[(j["case"], j["budget_ms"])] = g.parse(text).get("cost")
    rng = random.Random(g.SEED)
    summary = {}
    for budget in (10000, 30000):
        keys = sorted(k for k in scored if k[1] == budget and all((v, *k) in by for v in NAMES))
        S = {v: [] for v in NAMES}
        per_case = []
        for k in keys:
            costs = {v: by[(v, *k)] for v in NAMES}
            found = [c for c in [*costs.values(), scored[k]] if c is not None]
            ref = min(found) if found else None
            for v, c in costs.items():
                S[v].append(0.0 if c is None or ref is None else (ref + 1) / (c + 1))
            per_case.append({"case": k[0], "ref": ref, "r1_scored": scored[k], **costs})
        cell = {"n": len(keys), "means": {v: g.mean_ci(S[v], rng) for v in NAMES}, "per_case": per_case}
        for base in ("r2.1", "r1"):
            for v in NAMES:
                if v != base:
                    d = [a - b for a, b in zip(S[v], S[base])]
                    cell[f"{v}_minus_{base}"] = {**g.mean_ci(d, rng), "better": sum(x > 1e-12 for x in d),
                                                 "tie": sum(abs(x) <= 1e-12 for x in d), "worse": sum(x < -1e-12 for x in d)}
        summary[f"{budget // 1000}s"] = cell
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1))
    for name, c in summary.items():
        print(f"== {name} n={c['n']}")
        for v in NAMES:
            m = c["means"][v]
            print(f"  {v:9s} {m['mean']:.4f} [{m['lo']:.4f},{m['hi']:.4f}]")
        for base in ("r2.1", "r1"):
            for v in NAMES:
                if v != base:
                    d = c[f"{v}_minus_{base}"]
                    print(f"  {v:9s}-{base:4s} {d['mean']:+.4f} [{d['lo']:+.4f},{d['hi']:+.4f}] "
                          f"better {d['better']} tie {d['tie']} worse {d['worse']}")


if __name__ == "__main__":
    {"run": run, "score": score}[sys.argv[1]]()
