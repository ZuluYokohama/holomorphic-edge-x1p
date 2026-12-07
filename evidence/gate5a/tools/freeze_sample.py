"""Gate 5a: freeze one fitting instance per family with a fixed seed, before any solver runs."""
import csv, hashlib, json, random, sys
from collections import defaultdict
from pathlib import Path
H = Path(r"C:\Users\Deving-1\hx5")
SEED = 20261129
rows = [json.loads(l) for l in open(H / "fit_anytime.jsonl")]
best = {r[0].strip(): {"best_cost": r[1].strip()} for r in list(csv.reader(open(H / "dl/best_costs.csv")))[1:]}
fam = defaultdict(list)
for r in rows:
    if r["result"] == "fits":
        fam[r["family"]].append(r["instance"])
rng = random.Random(SEED)
sample = []
for f in sorted(fam):
    pick = rng.choice(sorted(fam[f]))
    b = best.get(pick) or best.get(pick.removesuffix(".xz")) or {}
    text = (H / "inst/anytime" / pick.removesuffix(".xz")).read_bytes()
    sample.append({"family": f, "instance": pick, "best_cost": b.get("best_cost"),
                   "sha256": hashlib.sha256(text).hexdigest(), "bytes": len(text)})
doc = {"schema": "hhx-edge-x1p.gate5a-sample.v1", "seed": SEED, "rule": "one fitting instance per family, random.Random(seed).choice over sorted names",
       "source": "mse24-anytime-weighted.zip", "fit_report": "fit_anytime.jsonl",
       "fit_report_sha256": hashlib.sha256((H / "fit_anytime.jsonl").read_bytes()).hexdigest(), "instances": sample}
blob = json.dumps(doc, sort_keys=True, indent=1).encode()
(H / "g5a/sample.json").write_bytes(blob)
print("sample sha256", hashlib.sha256(blob).hexdigest(), len(sample), "instances;",
      sum(s["best_cost"] in (None, "-1") for s in sample), "without best cost")
