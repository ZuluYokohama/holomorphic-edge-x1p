"""Gate 5a runner: sequential, alternating solver order, SYS-rail energy per job, independent verification.
Resumable: jobs already in results.jsonl are skipped."""
import json, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, r"C:\Users\Deving-1\Documents\ChatGPT\NW_ENGINE_PRO 2\holomorphic_edge_x1p\tools")
import gate3_windows as g

TEST = os.environ.get("G5A_TEST") == "1"
H = Path(r"C:\Users\Deving-1\hx5"); G = H / ("g5a_test" if TEST else "g5a"); BIN = H / "hxbin"
# r2 overrides: G5A_BIN picks the HX binaries/kernel, G5A_OUT the output folder (name under hx5).
# The independent verifier stays the r1 scored one in hxbin, whatever G5A_BIN says.
VERIFY = BIN / "hhx_wcnf_verify.exe"
if os.environ.get("G5A_BIN"):
    BIN = H / os.environ["G5A_BIN"]
if os.environ.get("G5A_OUT"):
    G = H / os.environ["G5A_OUT"]
HTP = r"C:\Users\Deving-1\AppData\Local\uv\cache\archive-v0\l_2DHgE2tH1r3uuD\onnxruntime_qnn\QnnHtp.dll"
PY = H / "winvenv/Scripts/python.exe"
BUDGET_S = float(os.environ.get("G5A_BUDGET", "60"))
SOLVERS = ["hxC", "spb", "hxA", "nuwls", "ttg", "highs", "eval", "rc2"]
WSL = {"spb", "nuwls", "ttg", "eval", "rc2"}
sample = json.loads((H / "g5a/sample.json").read_text())["instances"]
SOLVERS = os.environ.get("G5A_SOLVERS", ",".join(SOLVERS)).split(",")   # r2: allowed outside TEST too
G.mkdir(exist_ok=True)
if TEST:
    (G / "idle.json").write_text("{}")
results_path = G / "results.jsonl"
done = set()
if results_path.exists():
    for line in results_path.read_text().splitlines():
        r = json.loads(line); done.add((r["instance"], r["solver"]))

def verify(wcnf, o_line, v_line, logpath):
    if not (o_line and v_line):
        return {"verified": False, "cost": None, "reason": "no_witness"}
    logpath.write_text(f"{o_line}\ns SATISFIABLE\n{v_line}\n", newline="\n")
    p = subprocess.run([str(VERIFY), str(wcnf), str(logpath)], capture_output=True, text=True, timeout=600)
    ok = p.returncode == 0
    cost = int(p.stdout.split("soft_cost=")[1].split()[0]) if ok else None
    return {"verified": ok, "cost": cost, "reason": None if ok else (p.stderr.strip() or f"exit {p.returncode}")}

def hx_job(arm, wcnf, jobdir):
    inc = jobdir / "inc"
    exe = BIN / ("hx1p_gate3.exe" if arm == "A" else "hx1p_gate3_adreno.exe")
    argv = [str(exe), str(wcnf), arm, str(int(BUDGET_S * 1000)), "1", str(BIN / "hx1p_gate3_adreno.cl"), HTP, str(VERIFY), str(inc)]
    t0 = time.time()
    with open(jobdir / "stdout.json", "wb") as o, open(jobdir / "stderr.txt", "wb") as e:
        try:
            rc = subprocess.run(argv, stdout=o, stderr=e, timeout=BUDGET_S + 60).returncode
        except subprocess.TimeoutExpired:
            rc = "outer_timeout"
    wall = time.time() - t0
    best = None
    for w in sorted(inc.glob("witness-*.log")) if inc.exists() else []:
        if w.stat().st_mtime - t0 > BUDGET_S:
            continue
        lines = w.read_text().splitlines()
        o = next((l for l in lines if l.startswith("o ")), None); v = next((l for l in lines if l.startswith("v ")), None)
        if o and v and (best is None or int(o[2:]) < int(best[0][2:])):
            best = (o, v)
    raw = {}
    try:
        raw = json.loads((jobdir / "stdout.json").read_text())
    except ValueError:
        pass
    return {"exit": rc, "wall_s": wall, "o": best and best[0], "v": best and best[1],
            "passed": raw.get("passed"), "memory": raw.get("memory"), "witness_files": len(list(inc.glob("witness-*.log"))) if inc.exists() else 0}

def wsl_job(solver, name, jobdir, key):
    wout = "/mnt/c/" + str(jobdir).replace("C:\\", "").replace("\\", "/")
    t0 = time.time()
    try:
        rc = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--", "bash", "/mnt/c/Users/Deving-1/hx5/scripts/run1.sh",
                             solver, name, wout, key, str(int(BUDGET_S))], stdin=subprocess.DEVNULL, capture_output=True, timeout=BUDGET_S + 120).returncode
    except subprocess.TimeoutExpired:
        rc = "outer_timeout"
    wall = time.time() - t0
    fin = (jobdir / "final.txt").read_text().splitlines() if (jobdir / "final.txt").exists() else []
    o = next((l for l in fin if l.startswith("o ")), None); v = next((l for l in fin if l.startswith("v ")), None)
    tm = (jobdir / "time.txt").read_text().split() if (jobdir / "time.txt").exists() else []
    rss = int(tm[-2]) * 1024 if len(tm) >= 2 and tm[-2].isdigit() else None
    inner = (jobdir / "rc.txt").read_text().strip() if (jobdir / "rc.txt").exists() else None
    return {"exit": rc, "inner_exit": inner, "wall_s": wall, "o": o, "v": v, "peak_rss_bytes": rss}

def highs_job(wcnf, jobdir):
    t0 = time.time()
    with open(jobdir / "stdout.txt", "wb") as o, open(jobdir / "stderr.txt", "wb") as e:
        try:
            rc = subprocess.run([str(PY), "-I", str(H / "tools/highsrun.py"), str(wcnf), str(BUDGET_S)],
                                stdout=o, stderr=e, timeout=BUDGET_S + 5).returncode
        except subprocess.TimeoutExpired:
            rc = "outer_timeout"
    wall = time.time() - t0
    lines = (jobdir / "stdout.txt").read_text(errors="replace").splitlines()
    o = next((l for l in reversed(lines) if l.startswith("o ")), None); v = next((l for l in reversed(lines) if l.startswith("v ")), None)
    return {"exit": rc, "wall_s": wall, "o": o, "v": v}

with g.WindowsTelemetry(context_counters=False) as tel:
    if not (G / "idle.json").exists():
        time.sleep(10); a = tel.sample(); time.sleep(30); b = tel.sample()
        (G / "idle.json").write_text(json.dumps(g.evaluate_energy(a, b)))
    for i, inst in enumerate(sample):
        name = inst["instance"].removesuffix(".xz"); wcnf = H / "inst/anytime" / name
        order = SOLVERS[i % len(SOLVERS):] + SOLVERS[:i % len(SOLVERS)]
        for solver in order:
            if (inst["instance"], solver) in done:
                continue
            key = f"{i:02d}_{solver}"; jobdir = G / "runs" / key; jobdir.mkdir(parents=True, exist_ok=True)
            time.sleep(3)
            s0 = tel.sample()
            if solver in ("hxA", "hxC"):
                r = hx_job(solver[-1], wcnf, jobdir)
            elif solver == "highs":
                r = highs_job(wcnf, jobdir)
            else:
                r = wsl_job(solver, name, jobdir, key)
            s1 = tel.sample()
            energy = g.evaluate_energy(s0, s1)
            ver = verify(wcnf, r.pop("o"), r.pop("v"), jobdir / "verify_input.log")
            row = {"instance": inst["instance"], "family": inst["family"], "best_cost": inst["best_cost"], "solver": solver,
                   "order": order.index(solver), **r, **ver, "energy_j": energy.get("energy_j"),
                   "energy_reason": energy.get("reason"), "energy_window_s": energy.get("qpc_elapsed_s")}
            with open(results_path, "a") as f:
                f.write(json.dumps(row) + "\n")
            print(f"{key} {inst['family'][:24]:24s} {solver:6s} cost={ver['cost']} best={inst['best_cost']} "
                  f"wall={r['wall_s']:.1f}s E={energy.get('energy_j')}", flush=True)
