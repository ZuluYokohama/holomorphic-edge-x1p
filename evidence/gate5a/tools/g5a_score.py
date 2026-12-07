"""Gate 5a scoring: MSE anytime score per instance, bootstrap 95% CIs over instances, energy per verified witness.
Usage: g5a_score.py <results.jsonl> <out_dir>"""
import csv, json, random, sys
from collections import defaultdict
from pathlib import Path

rows = [json.loads(l) for l in open(sys.argv[1])]
out = Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
idle = {}
try:
    idle = json.loads((Path(sys.argv[1]).parent / "idle.json").read_text())
except (OSError, ValueError):
    pass
idle_w = (idle.get("energy_j") or 0) / idle["qpc_elapsed_s"] if idle.get("energy_j") else None

by_inst = defaultdict(dict)
for r in rows:
    by_inst[r["instance"]][r["solver"]] = r
solvers = sorted({r["solver"] for r in rows})
instances = sorted(by_inst)

ref = {}
for i in instances:
    found = [r["cost"] for r in by_inst[i].values() if r["verified"]]
    known = by_inst[i][next(iter(by_inst[i]))]["best_cost"]
    known = None if known in (None, "-1", -1) else int(known)
    cands = ([known] if known is not None else []) + found
    ref[i] = min(cands) if cands else None   # a run that beats the published best caps everyone at 1.0

def score(r):
    if not r or not r["verified"] or ref[r["instance"]] is None:
        return 0.0
    return (ref[r["instance"]] + 1) / (r["cost"] + 1)

S = {s: [score(by_inst[i].get(s)) for i in instances] for s in solvers}

def boot_mean(xs, n=10000, seed=20261129):
    rng = random.Random(seed); k = len(xs)
    ms = sorted(sum(xs[rng.randrange(k)] for _ in range(k)) / k for _ in range(n))
    return ms[int(.025 * n)], ms[int(.975 * n)]

summary = []
for s in solvers:
    rs = [by_inst[i].get(s) for i in instances]
    ver = [r for r in rs if r and r["verified"]]
    ej = [r["energy_j"] for r in rs if r and r.get("energy_j") is not None]
    lo, hi = boot_mean(S[s])
    row = {"solver": s, "instances": len(instances), "verified": len(ver),
           "mean_score": sum(S[s]) / len(instances), "ci95_lo": lo, "ci95_hi": hi,
           "best_known_matched": sum(1 for r in ver if r["cost"] == ref[r["instance"]]),
           "energy_measured": len(ej), "mean_energy_j": sum(ej) / len(ej) if ej else None,
           "j_per_verified": (sum(r["energy_j"] for r in ver if r.get("energy_j") is not None) /
                              max(1, sum(1 for r in ver if r.get("energy_j") is not None))) if ver else None}
    if idle_w and ej:
        net = [r["energy_j"] - idle_w * r["energy_window_s"] for r in rs if r and r.get("energy_j") is not None]
        row["mean_net_energy_j"] = sum(net) / len(net)
    summary.append(row)
summary.sort(key=lambda r: -r["mean_score"])

pairs = []
for base in ("hxC", "hxA", "hxC_r2", "hxA_r2"):   # r2 rows are merged in under these names
    if base not in S:
        continue
    for s in solvers:
        if s == base:
            continue
        d = [a - b for a, b in zip(S[base], S[s])]
        lo, hi = boot_mean(d)
        pairs.append({"hx": base, "vs": s, "mean_diff": sum(d) / len(d), "ci95_lo": lo, "ci95_hi": hi,
                      "hx_better": sum(x > 1e-12 for x in d), "tie": sum(abs(x) <= 1e-12 for x in d),
                      "baseline_better": sum(x < -1e-12 for x in d)})

with open(out / "per_instance.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["family", "instance", "reference_cost", *[f"{s}_cost" for s in solvers], *[f"{s}_score" for s in solvers]])
    for k, i in enumerate(instances):
        fam = by_inst[i][next(iter(by_inst[i]))]["family"]
        w.writerow([fam, i, ref[i], *[(by_inst[i].get(s) or {}).get("cost") for s in solvers], *[round(S[s][k], 6) for s in solvers]])
(out / "summary.json").write_text(json.dumps({"idle_power_w": idle_w, "solvers": summary, "paired": pairs}, indent=1))
print(f"{'solver':8s} {'score':>6s} {'95% CI':>15s} {'verif':>5s} {'=best':>5s} {'J/job':>7s} {'J/verif':>8s}")
for r in summary:
    print(f"{r['solver']:8s} {r['mean_score']:6.3f} [{r['ci95_lo']:.3f},{r['ci95_hi']:.3f}] {r['verified']:5d} {r['best_known_matched']:5d} "
          f"{(r['mean_energy_j'] or 0):7.1f} {(r['j_per_verified'] or 0):8.1f}")
for p in pairs:
    print(f"{p['hx']} - {p['vs']:6s} {p['mean_diff']:+.3f} [{p['ci95_lo']:+.3f},{p['ci95_hi']:+.3f}]  hx>{p['hx_better']} ={p['tie']} <{p['baseline_better']}")
