"""Merge r1 + r2.1 Gate 5a rows, score all 32 and the clean 0-17 subset, and copy evidence into the repo."""
import json, shutil, subprocess, sys
from pathlib import Path

H = Path(r"C:\Users\Deving-1\hx5")
REPO = Path(r"C:\Users\Deving-1\Documents\ChatGPT\NW_ENGINE_PRO 2\holomorphic_edge_x1p")
EV = REPO / "evidence" / "gate5a"
PY = sys.executable

sample = json.loads((H / "g5a/sample.json").read_text())["instances"]
idx = {x["instance"]: i for i, x in enumerate(sample)}
r1 = [json.loads(l) for l in open(H / "g5a/results.jsonl")]
r2 = [json.loads(l) for l in open(H / "g5a_r2/results.jsonl")]
for r in r2:
    r["solver"] += "_r2"
rows = r1 + r2
assert len({(r["instance"], r["solver"]) for r in rows}) == len(rows) == 32 * 10, len(rows)

for name, keep in (("g5a_merged", lambda r: True), ("g5a_merged18", lambda r: idx[r["instance"]] < 18)):
    d = H / name
    d.mkdir(exist_ok=True)
    with open(d / "results.jsonl", "w") as f:
        for r in rows:
            if keep(r):
                f.write(json.dumps(r) + "\n")
    shutil.copy2(H / "g5a/idle.json", d / "idle.json")
    subprocess.run([PY, str(H / "tools/g5a_score.py"), str(d / "results.jsonl"), str(d / "score")], check=True)

if EV.exists():
    shutil.rmtree(EV)
for sub in ("score_all32", "score_clean18", "g3_regression", "selftest", "tools"):
    (EV / sub).mkdir(parents=True)
copies = {
    H / "g5a/sample.json": EV / "sample.json",
    H / "g5a/idle.json": EV / "idle.json",
    H / "g5a/disturbance.md": EV / "disturbance.md",
    H / "g5a/results.jsonl": EV / "results_r1_and_baselines.jsonl",
    H / "g5a/wsl_broken/results_broken.jsonl": EV / "results_wsl_broken_archived.jsonl",
    H / "g5a_r2/results.jsonl": EV / "results_r2_1_hx_60s.jsonl",
    H / "g5a_screen_r2/results.jsonl": EV / "results_r2_1_hx_screen_5s.jsonl",
    H / "g5a_merged/score/summary.json": EV / "score_all32/summary.json",
    H / "g5a_merged/score/per_instance.csv": EV / "score_all32/per_instance.csv",
    H / "g5a_merged18/score/summary.json": EV / "score_clean18/summary.json",
    H / "g5a_merged18/score/per_instance.csv": EV / "score_clean18/per_instance.csv",
    H / "g3r/summary.json": EV / "g3_regression/summary.json",
    H / "g3r/results.jsonl": EV / "g3_regression/results.jsonl",
    H / "g3r/results_r2a_armC.jsonl": EV / "g3_regression/results_r2_original_armC_archived.jsonl",
    H / "g3r/r2bin.json": EV / "g3_regression/r2_1_binary_sha256.json",
    REPO / "build/r2_cpu_selftest.json": EV / "selftest/r2_cpu_selftest.json",
    REPO / "build/r2_verify_selftest.json": EV / "selftest/r2_verify_selftest.json",
}
for t in ("g5a_run.py", "g5a_score.py", "g3_regress.py", "g5a_finalize.py", "fitfilter.py", "freeze_sample.py", "highsrun.py"):
    copies[H / "tools" / t] = EV / "tools" / t
copies[H / "scripts/run1.sh"] = EV / "tools/run1.sh"
missing = [str(s) for s in copies if not s.exists()]
for s, d in copies.items():
    if s.exists():
        shutil.copy2(s, d)
print("copied", len(copies) - len(missing), "missing", missing)
