"""Strict-cutoff binary search for a minimum-Toffoli NCT circuit."""
from __future__ import annotations

import subprocess
import tempfile
import time
from pathlib import Path

from .checker import Gate, parse_circuit, resource_counts, satisfies
from .encode import Instance, build, circuit_from_model

ROOT = Path(__file__).resolve().parents[2]
SOLVER = ROOT / "build" / "hx1p_cpu"


def ensure_solver() -> Path:
    if SOLVER.exists():
        return SOLVER
    SOLVER.parent.mkdir(parents=True, exist_ok=True)
    sources = ["src/hx1p_types.c", "src/hx1p_wcnf.c", "src/hx1p_oryon_cdcl_wmaxsat.c", "src/hx1p_cpu_main.c"]
    subprocess.run(
        ["gcc", "-std=c11", "-O3", "-Wall", "-Wextra", "-Werror", "-Iinclude",
         *sources, "-o", str(SOLVER)],
        cwd=ROOT, check=True,
    )
    return SOLVER


def run_solver(wcnf: str, cutoff: int, timeout: float) -> dict:
    ensure_solver()
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "block.wcnf"
        path.write_text(wcnf)
        started = time.perf_counter()
        try:
            proc = subprocess.run(
                [str(SOLVER), str(path), str(cutoff)],
                capture_output=True, text=True, timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            return {"status": "timeout", "seconds": time.perf_counter() - started,
                    "stdout": (exc.stdout or b"").decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")}
        seconds = time.perf_counter() - started
    text = proc.stdout
    status = "unknown"
    cost = None
    model = ""
    for line in text.splitlines():
        if line.startswith("s "):
            status = line[2:].strip().lower()
        elif line.startswith("o "):
            cost = int(line[2:].strip())
        elif line.startswith("v "):
            model = line[2:].strip()
    if "unsatisfiable" in status:
        kind = "unsat"
    elif "optimum" in status:
        kind = "optimum"
    elif proc.returncode == 0 and "satisfiable" in status:
        kind = "feasible"
    else:
        kind = "unknown"
    return {"status": kind, "cost": cost, "model": model, "seconds": seconds, "returncode": proc.returncode}


def binary_search(instance: Instance, timeout: float) -> dict:
    """Search for the minimum Toffoli count. A cutoff of k asks for cost < k.

    One OPTIMUM answer is globally optimal: the r2.1 core keeps optimizing under
    the cutoff. UNSAT only raises the lower bound.
    """
    lo = 0
    # cutoff k asks for cost < k, so k = steps + 1 still admits an all-Toffoli horizon.
    hi = instance.steps + 2
    calls = []
    best = None
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        answer = run_solver(instance.text, mid, timeout)
        calls.append({"cutoff": mid, **{k: v for k, v in answer.items() if k != "model"}})
        if answer["status"] == "unsat":
            lo = mid
            continue
        if answer["status"] == "optimum" and answer["model"]:
            gates = circuit_from_model(instance, answer["model"])
            best = {"cost": answer["cost"], "gates": gates, "cutoff": mid}
            return {"optimum": answer["cost"], "gates": gates, "calls": calls,
                    "lower_bound": answer["cost"], "seconds": sum(c["seconds"] for c in calls)}
        return {"optimum": None, "gates": None, "calls": calls, "lower_bound": lo,
                "seconds": sum(c["seconds"] for c in calls), "stopped": answer["status"]}
    return {"optimum": None if best is None else best["cost"], "gates": None if best is None else best["gates"],
            "calls": calls, "lower_bound": lo, "seconds": sum(c["seconds"] for c in calls)}


def synthesize(worlds, steps: int, roles, cases, ancilla_ids: list[int], timeout: float,
               read_only: tuple[int, ...] = (), controls: tuple[int, ...] | None = None) -> dict:
    instance = build(worlds, [tuple(expect) for _init, expect in cases], steps, roles, read_only, controls)
    found = binary_search(instance, timeout)
    gates = [Gate(line.split()[0], tuple(int(tok[1:]) for tok in line.split()[1:]))
             for line in (found["gates"] or [])]
    checked = bool(gates) and satisfies(gates, cases, ancilla_ids)
    counts = resource_counts(gates, len(ancilla_ids)) if gates else None
    return {
        "vars": instance.nvars,
        "clauses": instance.nclauses,
        "steps": steps,
        "worlds": len(worlds),
        "qubits": roles.n,
        "checked": checked,
        "counts": counts,
        "gates": found["gates"],
        "optimum": found["optimum"],
        "lower_bound": found["lower_bound"],
        "seconds": found["seconds"],
        "calls": found["calls"],
        "stopped": found.get("stopped"),
    }
